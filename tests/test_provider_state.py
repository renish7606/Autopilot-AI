"""Local counters use isolated databases and simulated model responses."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx
import pytest

from autopilot_ai.ai import runtime, state, providers
from autopilot_ai.memory import TaskMemory
from autopilot_ai.planner import ModelPlannerError, _request_ollama_plan


def test_usage_and_preferences_survive_restart_without_payloads(tmp_path, monkeypatch):
    path = tmp_path/"agent.db"
    ai = TaskMemory(path).ai
    policy = ai.update({**ai.preferences().model_dump(), "questions":"ollama"})
    monkeypatch.setenv("OLLAMA_HOST","http://127.0.0.1:11434")
    monkeypatch.setenv("AUTOPILOT_MODEL","model-test")
    def reply(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST",url),json={
            "message":{"content":"sensitive answer"}, "prompt_eval_count":31,"eval_count":4})
    monkeypatch.setattr(httpx, "post", reply)
    with runtime.selected("auto", lambda *args:pytest.fail("cloud"), ai), runtime.general_information():
        assert runtime.generate("sensitive question","private instructions",2)=="sensitive answer"
    reopened = TaskMemory(path).ai
    assert reopened.preferences()==policy
    row, = reopened.usage()
    assert row["provider"]=="ollama" and row["tokens"]==35 and row["inputs"]==31 and row["outputs"]==4
    assert b"sensitive" not in path.read_bytes() and b"private instructions" not in path.read_bytes()
    reopened.reset()
    assert not ai.usage() and ai.preferences()==policy


def test_dashboard_tool_planner_is_local_and_counted(monkeypatch):
    ai = TaskMemory(":memory:").ai
    ai.update({**ai.preferences().model_dump(), "privacy":"local"})
    monkeypatch.setenv("AUTOPILOT_MODEL","model-test")
    monkeypatch.setattr("autopilot_ai.planner.urlopen",lambda *a,**kw:pytest.fail("CLI transport"))
    def respond(url, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        return httpx.Response(200, request=httpx.Request("POST",url),json={
            "message":{"content":"{}"}, "prompt_eval_count":10,"eval_count":2})
    monkeypatch.setattr(httpx, "post", respond)
    with runtime.selected("auto", lambda *args:pytest.fail("cloud"), ai):
        monkeypatch.setenv("OLLAMA_HOST","https://example.invalid")
        with pytest.raises(ModelPlannerError, match="local model"):
            _request_ollama_plan("private", {}, "instructions", 2)
        monkeypatch.setenv("OLLAMA_HOST","http://127.0.0.1:11434")
        assert _request_ollama_plan("private", {}, "instructions", 2)=="{}"
    row, = ai.usage()
    assert row["tokens"]==12 and row["failures"]==1


def test_daily_usage_aggregates_and_excludes_old_records(monkeypatch):
    today = date(2026,6,10)
    ai = TaskMemory(":memory:").ai
    prefs = ai.preferences()
    for age in [31,29,7,6,1,0,0]:
        monkeypatch.setattr(state,"_today",lambda:today-timedelta(days=age))
        with ai.measure("gemini","gemini-test",prefs):
            state.tokens(2,3,6)
    assert ai.usage(30)[0]["requests"]==6
    assert ai.usage(7)[0]["requests"]==4
    assert ai.usage(1)[0]["tokens"]==12
    with pytest.raises(providers.ProviderError):
        with ai.measure("openai","gpt-test",prefs):
            raise providers.ProviderError("no answer")
    failed = next(r for r in ai.usage() if r["provider"]=="openai")
    assert failed["failures"]==1 and failed["tokens"] is None
    with ai.measure("openai","gpt-test",prefs):
        state.tokens(None,None,15)
    partial = next(r for r in ai.usage() if r["provider"]=="openai")
    assert partial["measured"]==1 and partial["tokens"]==15
    assert partial["inputs"] is None and partial["outputs"] is None


def test_parallel_counters_and_tracking_disabled_in_flight(tmp_path):
    ai = TaskMemory(tmp_path/"memory.db").ai
    prefs = ai.preferences()
    def infer(i):
        with ai.measure("openai","gpt-test",prefs):
            state.tokens(i,1)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(infer,range(12)))
    with ai.measure("openai","gpt-test",prefs):
        state.tokens(300,1)
        ai.update({**prefs.model_dump(),"tracking":False})
    row, = ai.usage()
    assert row["requests"]==12 and row["tokens"]==sum(range(12))+12
    assert row["measured"]==12


def test_reset_during_generation_does_not_restore_old_counters(tmp_path):
    path=tmp_path/"memory.db"
    ai=TaskMemory(path).ai
    prefs=ai.preferences()
    with ai.measure("gemini","gemini-test",prefs):
        state.tokens(10,3)
        ai.reset()
    assert not TaskMemory(path).ai.usage()
    with ai.measure("gemini","gemini-test",prefs):
        state.tokens(None,None)
    row,=TaskMemory(path).ai.usage()
    assert row["requests"]==1 and row["tokens"] is None
