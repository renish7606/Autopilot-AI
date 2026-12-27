"""Real SDK serialization over an in-memory transport. No account or billing required."""

import json
import os
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from autopilot_ai.ai import credentials, providers, runtime
from autopilot_ai import app_windows
from autopilot_ai.ai import tasks
from autopilot_ai.contracts import Verification
from autopilot_ai.connectors import cloud_auth
from autopilot_ai.memory import TaskMemory
from autopilot_ai.web import server


HEADERS = {"origin": "http://127.0.0.1:8000", "x-autopilot-ai": "1"}
KEY = "fake-key-for-offline-tests-only"
MODELS = {"gemini": "gemini-test", "openai": "gpt-test"}


@pytest.fixture
def store(monkeypatch):
    entries = {}

    def vault(name, action="read", value=None):
        assert name in ("ai-openai", "ai-gemini")
        if action == "save":
            entries[name] = value
        if action == "delete":
            entries.pop(name, None)
        return entries.get(name)

    monkeypatch.setattr(cloud_auth, "vault", vault)
    return entries


@pytest.fixture
def wire(monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"object": "list", "data": [
                {"id": "gpt-test", "object": "model"}, {"id": "gpt-image-1", "object": "model"}],
                "models": [{"name": "models/gemini-test", "supportedGenerationMethods": ["generateContent"]}]})
        if request.url.host == "api.openai.com":
            return httpx.Response(200, json={"usage":{"input_tokens":7,"output_tokens":8,"total_tokens":15},
                "status": "completed", "output": [{"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "Answer"}]}]})
        return httpx.Response(200, json={"usageMetadata":{"promptTokenCount":5,"candidatesTokenCount":7,
            "thoughtsTokenCount":6,"totalTokenCount":18},"candidates": [{"finishReason": "STOP", "content": {
            "role": "model", "parts": [{"text": "Answer"}]}}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, req: handle(req))
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://example.invalid")
    return requests


@pytest.mark.parametrize("provider", MODELS)
def test_sdk_requests(provider, wire):
    model = MODELS[provider]
    assert providers.models(provider, KEY) == [model]
    assert providers.complete(provider, KEY, model, "question", "rules", 10) == "Answer"
    schema = {"type": "object", "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
              "required": ["questions"]}
    assert providers.complete(provider, KEY, model, "quiz", "rules", 10, schema) == "Answer"
    assert len(wire) == 3
    for request in wire:
        assert KEY not in str(request.url) and KEY.encode() not in request.content
        assert request.url.scheme == "https"
        if provider == "openai":
            assert request.headers["authorization"] == f"Bearer {KEY}"
            assert request.url.host == "api.openai.com"
        else:
            assert request.headers["x-goog-api-key"] == KEY
            assert request.url.host == "generativelanguage.googleapis.com"
    data = json.loads(wire[-1].content)
    if provider == "openai":
        assert wire[-1].url.path == "/v1/responses" and data["store"] is False
        assert data["text"]["format"]["type"] == "json_schema"
    else:
        assert wire[-1].url.path == "/v1beta/models/gemini-test:generateContent"
        assert data["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.parametrize("provider", MODELS)
@pytest.mark.parametrize("status", [302, 401, 429, 500])
def test_redacted_failures_no_retries(provider, status, monkeypatch):
    seen = []

    def fail(self, req):
        seen.append(req)
        return httpx.Response(status, headers={"location": "https://example.invalid/"},
                              json={"error": {"code": status, "message": KEY}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fail)
    with pytest.raises(providers.ProviderError) as error:
        providers.complete(provider, KEY, MODELS[provider], "document", "rules", 10)
    assert KEY not in str(error.value) and len(seen) == 1
    assert isinstance(error.value, providers.Unavailable) == (status in (429, 500))


@pytest.fixture
def app(tmp_path, monkeypatch, store):
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", tmp_path)
    monkeypatch.setattr(server, "_memory", TaskMemory(":memory:"))
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    with TestClient(server.app, headers=HEADERS) as client:
        yield client


@pytest.mark.parametrize("provider", MODELS)
def test_settings_without_disclosure(provider, app, store, wire):
    base = f"/api/ai/{provider}/"
    args = {"key": KEY, "model": MODELS[provider]}
    assert app.post(base+"save", json=args, headers={"origin": "https://example.org"}).status_code == 403
    assert app.post(base+"test", json=args, headers={"x-autopilot-ai": ""}).status_code == 403
    for payload in [{"key": [KEY]}, {"key": KEY*100}, {"key": KEY, "url": KEY}]:
        bad = app.post(base+"test", json=payload)
        assert bad.status_code == 400 and KEY not in bad.text
    assert not wire and not store
    assert app.post(base+"test", json=args).json() == {"models": [MODELS[provider]]}
    assert not store
    saved = app.post(base+"save", json=args)
    assert saved.json()["configured"] and KEY not in saved.text
    status = app.post(base+"status")
    assert KEY not in status.text and status.json()["model"] == MODELS[provider]
    assert app.post(base+"save", json={**args, "model": "bogus"}).status_code == 400
    assert app.post(base+"save", json={**args, "key": KEY+"2"}).status_code == 200
    assert store["ai-"+provider]["key"] == KEY+"2"
    assert app.post(base+"remove").json()["configured"] is False
    assert not store


def until(ws, name):
    for _ in range(12):
        event = ws.receive_json()
        assert KEY not in str(event)
        if event["event"] == name:
            return event
        assert event["event"] not in ("error", "task_failed", "task_completed", "approval_denied", "approval_required", "clarification"), event
    pytest.fail("Missing " + name)


@pytest.mark.parametrize("provider", MODELS)
def test_cloud_review_and_local_tools(app, store, wire, provider):
    store["ai-"+provider] = {"key": KEY, "model": MODELS[provider], "revision": "a"}
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        request = {"type": "run_goal", "provider": provider, "goal": "List files in workspace"}
        ws.send_json(request)
        until(ws, "task_completed")
        for action in ("deny", "wrong", "approve", "revoke"):
            ws.send_json({**request, "goal": "Explain this", "document_text": "sensitive sample"})
            preview = until(ws, "approval_required")
            assert "sensitive sample" in preview["prompt"]
            assert len(wire) == (1 if action == "revoke" else 0)
            if action == "revoke":
                store.clear()
            decision = {"type": "deny" if action == "deny" else "approve", "session_id": preview["session_id"],
                        "approval_id": "wrong" if action == "wrong" else preview["approval_id"]}
            ws.send_json(decision)
            if action == "approve":
                answer = until(ws, "task_completed")["report"]
                assert answer["message"] == "Answer" and answer["provider"] == provider
                ws.send_json(decision)
                until(ws, "error")
            else:
                until(ws, "approval_denied" if action == "deny" else "error")
            history = server._memory.get_recent_history(preview["session_id"])
            assert "sensitive sample" not in str(history) and KEY not in str(history)
        assert len(wire) == 1


@pytest.mark.parametrize("connected,expected", [(("openai","gemini"), "gemini"), (("openai",), "openai")])
def test_auto_general_question_and_followup(app, store, wire, connected, expected):
    for provider in connected:
        store["ai-"+provider] = {"key": KEY, "model": MODELS[provider], "revision": "a"}
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        message = {"type": "run_goal", "provider": "auto"}
        for i, goal in enumerate(("Explain LangGraph in detail", "Give me an example")):
            ws.send_json({**message, "goal": goal})
            preview = until(ws, "approval_required")
            assert MODELS[expected] in str(preview) and len(wire) == i
            if i:
                assert "Previous answer:\nAnswer" in preview["prompt"]
                assert "Original question:\nExplain LangGraph in detail" in preview["prompt"]
                assert "follow-up" in preview["route_reason"].lower()
            message["session_id"] = preview["session_id"]
            ws.send_json({"type":"approve", "session_id":preview["session_id"], "approval_id":preview["approval_id"]})
            result = until(ws, "task_completed")["report"]
            assert result["provider"] == expected and result["model"] == MODELS[expected]
            assert server._memory.get_recent_history(preview["session_id"])[-1]["output"]["model"] == MODELS[expected]
            server._sessions.clear()  # the next turn must work from saved context too
        assert len(wire) == 2


def test_book_overview_is_reviewed_as_a_question(app, store, wire, monkeypatch):
    connect_both(store)
    monkeypatch.setattr("autopilot_ai.langgraph_agent.runner.run_langgraph_goal",
                        lambda *a,**kw:pytest.fail("A book title is not a file path"))
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        goal="summarize Atomic habits book"
        ws.send_json({"type":"run_goal","provider":"auto","goal":goal})
        review=until(ws,"approval_required")
        assert review["cloud_provider"]=="Gemini" and review["prompt"]==goal
        assert "general knowledge" in review["instructions"] and not wire
        decide(ws,review)
        report=until(ws,"task_completed")["report"]
        assert report["planner"]=="chat" and "No PDF was read" in report["summary"]
        assert report["provider"]=="gemini" and len(wire)==1


def test_auto_local_override_documents_and_tools(app, store, wire, monkeypatch):
    monkeypatch.setattr(runtime, "request_ollama_chat", lambda *a, **kw: "Local answer")
    monkeypatch.setenv("AUTOPILOT_MODEL", "local-test")
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        message = {"type":"run_goal", "provider":"auto", "goal":"What is gravity?"}
        for overrides in ({}, {"provider":"ollama"}, {"document_text":"private text", "goal":"Explain this"},
                          {"goal":"Make it shorter"}, {"goal":"Tell me more"}):
            ws.send_json({**message, **overrides})
            result = until(ws, "task_completed")["report"]
            assert result["provider"] == "ollama" and result["model"] == "local-test"
            message["session_id"] = result["session_id"]
            store["ai-gemini"] = {"key": KEY, "model":"gemini-test", "revision":"r"}
        ws.send_json({**message, "goal":"List files in workspace"})
        assert "provider" not in until(ws, "task_completed")["report"]
    assert not wire


def test_no_implicit_cloud_or_fallback(app, store, wire, monkeypatch):
    monkeypatch.setattr(runtime, "request_ollama_chat", lambda *a, **kw: "local answer")
    store["ai-openai"] = {"key": KEY, "model": "gpt-test", "revision": "r"}
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        message = {"type": "run_goal", "goal": "Explain gravity"}
        ws.send_json(message)
        assert until(ws, "task_completed")["report"]["message"] == "local answer"
        for value in ("gemini", "unrecognized", []):
            ws.send_json({**message, "provider": value})
            until(ws, "error")
    assert not wire


def decide(ws, event, decision="approve", **extra):
    ws.send_json({"type":decision, "session_id":event["session_id"], "approval_id":event["approval_id"], **extra})


def preferences(app, **changes):
    path = "/api/ai/preferences"
    original = app.post(path).json()
    response = app.post(path, json={**original, **changes})
    assert response.status_code == 200, response.text
    return response.json()


def connect_both(store):
    for name, model in MODELS.items():
        store["ai-"+name] = {"key":KEY,"model":model,"revision":"test"}


def test_mixed_session_does_not_reuse_a_model_or_private_context(app, store, wire, monkeypatch):
    connect_both(store)
    preferences(app, questions="openai", planning="gemini")
    local = []
    monkeypatch.setattr(runtime, "request_ollama_chat", lambda prompt,*a,**kw:
                        local.append(prompt) or "Private PDF answer")
    monkeypatch.setattr("autopilot_ai.tools.search_web", lambda query,max_results: {
        "query":query, "provider":"DDGS multi-provider metasearch", "count":1,
        "results":[{"rank":1, "title":"Test price", "url":"https://example.org/quote",
                    "snippet":"26 December 2024 24K gold ₹200 per gram."}]})
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        req = {"type":"run_goal", "provider":"auto"}
        for goal in ("Explain LangGraph", "Give me an example"):
            ws.send_json({**req, "goal":goal})
            review = until(ws, "approval_required")
            req["session_id"] = review["session_id"]
            assert review["model"] == MODELS["openai"]
            decide(ws,review)
            assert until(ws,"task_completed")["report"]["provider"] == "openai"
        ws.send_json({**req, "goal":"Explain this page", "document_text":"Private PDF text"})
        assert until(ws,"task_completed")["report"]["provider"] == "ollama"
        server._sessions.clear()
        ws.send_json({**req,"goal":"Give me an example"})
        assert until(ws,"task_completed")["report"]["provider"] == "ollama"
        assert len(local)==2 and "Private PDF answer" in local[-1] and "LangGraph" not in local[-1]
        ws.send_json({**req,"goal":"Make tables of 1 to 10 in Notepad"})
        review = until(ws,"approval_required")
        assert review["model"] == MODELS["gemini"] and "Private PDF" not in str(review)
        decide(ws,review,"deny")
        until(ws,"approval_denied")
        ws.send_json({**req,"goal":"Gold price 26/12/2024 in rupees"})
        result = until(ws,"task_completed")["report"]
        assert result["planner"]=="market" and "provider" not in result and "₹200" in result["message"]
        assert len(wire)==2 and len(local)==2
        history = server._memory.get_recent_history(req["session_id"])
        assert history[-1]["output"]["planner"]=="market"
        assert app.post("/api/ai/reset-usage",json={"confirm":True}).is_success
        assert server._memory.get_recent_history(req["session_id"]) == history


@pytest.mark.parametrize("status", [408, 429, 503, "timeout"])
def test_auto_transport_failure_requires_a_fresh_review(app, store, monkeypatch, status):
    connect_both(store)
    sent = []
    def fail(self, request):
        sent.append(request.url.host)
        if status=="timeout":
            raise httpx.ReadTimeout(KEY,request=request)
        return httpx.Response(status,json={"error":{"message":KEY,"code":status}})
    monkeypatch.setattr(httpx.HTTPTransport,"handle_request",fail)
    with app.websocket_connect("/ws/agent",headers=HEADERS) as ws:
        ws.send_json({"type":"run_goal","provider":"auto","goal":"Explain gravity"})
        decide(ws,until(ws,"approval_required"))
        backup = until(ws,"approval_required")
        assert backup["cloud_provider"]=="OpenAI"
        if status in ("timeout",408):
            assert "timed out" in backup["fallback"]
        decide(ws,backup,"deny")
        until(ws,"approval_denied")
    assert sent==["generativelanguage.googleapis.com"]


def test_manual_connection_error_and_offline_backup(app,store,wire,monkeypatch):
    from autopilot_ai.planner import ModelPlannerError
    def offline(*a,**kw):
        raise ModelPlannerError("offline")
    def unavailable(*a):
        raise providers.Unavailable("Gemini · rate limit")
    monkeypatch.setattr(runtime,"request_ollama_chat",offline)
    monkeypatch.setattr(providers,"complete",unavailable)
    store["ai-gemini"]={"key":KEY,"model":MODELS["gemini"],"revision":"x"}
    with app.websocket_connect("/ws/agent",headers=HEADERS) as ws:
        req={"type":"run_goal","goal":"Explain gravity"}
        ws.send_json({**req,"provider":"openai"})
        error=until(ws,"error")
        assert "Connect OpenAI" in error["message"] and error["recovery"]=="ai_settings"
        ws.send_json({**req,"provider":"auto"})
        decide(ws,until(ws,"approval_required"))
        decide(ws,until(ws,"approval_required"))
        report=until(ws,"task_failed")["report"]
        assert "Start Ollama" in report["message"] and "Gemini" in report["fallback"]
        assert report["provider"]=="ollama" and "model" in report
    assert not wire


def test_dashboard_settings_validation_and_scope(app, wire, store):
    connect_both(store)
    path = "/api/ai/preferences"
    original = app.post(path).json()
    assert original["questions"] == original["planning"] == "gemini"
    for url in (path, "/api/ai/usage", "/api/ai/reset-usage"):
        assert app.post(url, headers={"origin":"https://example.org"}).status_code == 403
        assert app.post(url, headers={"x-autopilot-ai":""}).status_code == 403
    for bad in ({"tracking":0}, {"planning":KEY}, {"questions":"auto"}, {"key":KEY}, {"privacy":"send"}):
        error = app.post(path, json={**original,**bad})
        assert error.status_code == 400 and KEY not in error.text
    assert app.post("/api/ai/usage", json={"days":True}).status_code == 400
    saved = preferences(app, questions="openai", planning="ollama", privacy="local")
    assert app.post(path, json=original).status_code == 400
    assert app.post(path).json() == saved
    for op in ("test","save"):
        assert app.post("/api/ai/gemini/"+op,json={"key":KEY}).status_code == 400
    assert app.post("/api/ai/gemini/remove").status_code == 200
    assert not wire


def test_auto_task_routes_and_sdk_usage(app, store, wire):
    connect_both(store)
    preferences(app, questions="openai", planning="gemini")
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        for goal, name, end in [("Explain gravity","OpenAI","task_completed"),
                                ("Make tables of 1 to 10 in Notepad","Gemini","clarification")]:
            ws.send_json({"type":"run_goal","provider":"auto","goal":goal})
            review = until(ws,"approval_required")
            assert review["cloud_provider"] == name and "Auto" in review["route_reason"]
            decide(ws,review)
            until(ws,end)  # Mock model returns plain text, so the plan must stop before desktop access.
        ws.send_json({"type":"run_goal","provider":"auto","goal":"Explain privacy"})
        decide(ws, until(ws,"approval_required"), "deny")
        until(ws,"approval_denied")
    usage = app.post("/api/ai/usage").json()
    rows = {r["provider"]:r for r in usage["models"]}
    assert len(wire)==2 and rows["openai"]["tokens"]==15 and rows["gemini"]["tokens"]==18
    assert rows["gemini"]["inputs"]==5 and rows["gemini"]["outputs"]==7
    assert rows["openai"]["requests"]==1 and rows["gemini"]["failures"]==0
    assert "gravity" not in str(usage) and KEY not in str(usage)
    assert app.post("/api/ai/reset-usage",json={"confirm":1}).status_code == 400
    assert app.post("/api/ai/reset-usage",json={"confirm":True}).status_code == 200
    assert not app.post("/api/ai/usage").json()["models"]


def test_privacy_enforced_when_settings_change_during_review(app, store, wire, monkeypatch):
    connect_both(store)
    monkeypatch.setattr(runtime,"request_ollama_chat",lambda *a,**kw:"Private answer")
    with app.websocket_connect("/ws/agent",headers=HEADERS) as ws:
        message = {"type":"run_goal","provider":"gemini","goal":"Explain gravity"}
        ws.send_json(message)
        pending = until(ws,"approval_required")
        preferences(app, privacy="local",tracking=False)
        decide(ws,pending)
        assert "changed" in until(ws,"error")["message"]
        for provider in ("auto","gemini","openai"):
            ws.send_json({**message,"provider":provider})
            result = until(ws,"task_completed")["report"]
            assert result["provider"]=="ollama" and "Local AI only" in result["route_reason"]
        assert not wire and not app.post("/api/ai/usage").json()["models"]
        preferences(app,privacy="no_context")
        ws.send_json({**message,"document_text":"private page"})
        assert until(ws,"task_completed")["report"]["provider"]=="ollama"
        ws.send_json(message)
        review = until(ws,"approval_required")
        decide(ws,review)
        until(ws,"task_completed")
        ws.send_json({**message,"session_id":review["session_id"],"goal":"Give me an example"})
        assert until(ws,"task_completed")["report"]["provider"]=="ollama"
    assert len(wire)==1


@pytest.mark.parametrize("backup,decision", [("openai","approve"), ("ollama","approve"), ("openai","deny")])
def test_fallback_needs_separate_consent(app, store, wire, monkeypatch, backup, decision):
    connect_both(store)
    if backup=="ollama":
        del store["ai-openai"]
    sent = []
    def generate(provider,*args):
        sent.append(provider)
        if provider=="gemini":
            raise providers.Unavailable("Gemini · Service unavailable")
        return "Second answer"
    monkeypatch.setattr(providers,"complete",generate)
    monkeypatch.setattr(runtime,"request_ollama_chat",lambda *a,**kw: sent.append("ollama") or "Second answer")
    with app.websocket_connect("/ws/agent",headers=HEADERS) as ws:
        ws.send_json({"type":"run_goal","provider":"auto","goal":"Explain fractions"})
        initial = until(ws,"approval_required")
        decide(ws,initial)
        second = until(ws,"approval_required")
        assert sent==["gemini"] and second["approval_id"] != initial["approval_id"]
        assert second["prompt"]==initial["prompt"] and "Gemini" in second["fallback"]
        assert second["cloud_provider"].lower()==backup
        decide(ws,second,decision)
        if decision=="approve":
            result=until(ws,"task_completed")["report"]
            assert result["provider"]==backup and result["fallback"]==second["fallback"]
            assert sent==["gemini",backup]
        else:
            assert "Fallback declined" in until(ws,"approval_denied")["message"] and sent==["gemini"]
    rows=app.post("/api/ai/usage").json()["models"]
    assert len(rows)==len(sent)
    assert sum(row["failures"] for row in rows)==1 and all(row["tokens"] is None for row in rows)


@pytest.mark.parametrize("mode,status,setting", [("gemini",503,"ask"),("auto",429,"off"),("auto",401,"ask")])
def test_no_implicit_retry_or_failure_disclosure(app, store, monkeypatch, mode, status, setting):
    connect_both(store)
    preferences(app,fallback=setting)
    sent=[]
    def fail(self, req):
        sent.append(req.url.host)
        return httpx.Response(status,json={"error":{"message":KEY,"code":status,"status":"UNAVAILABLE"}})
    monkeypatch.setattr(httpx.HTTPTransport,"handle_request",fail)
    with app.websocket_connect("/ws/agent",headers=HEADERS) as ws:
        ws.send_json({"type":"run_goal","provider":mode,"goal":"Explain physics"})
        decide(ws,until(ws,"approval_required"))
        assert ws.receive_json()["event"]=="planning"
        error=ws.receive_json()
        assert error["event"]=="error" and KEY not in str(error)
    assert sent==["generativelanguage.googleapis.com"]


@pytest.mark.parametrize("cloud_plan", [False, True])
def test_backup_outage_never_triggers_a_third_attempt(store, monkeypatch, cloud_plan):
    connect_both(store)
    ai = TaskMemory(":memory:").ai
    ai.update({**ai.preferences().model_dump(), "planning":"openai"})
    calls, approvals = [], []
    def unavailable(provider, *args):
        calls.append(provider)
        raise providers.Unavailable("Temporary outage")
    monkeypatch.setattr(providers, "complete", unavailable)
    monkeypatch.setattr(runtime, "request_ollama_chat", lambda *a,**kw:pytest.fail("Third attempt"))
    with runtime.selected("auto", lambda service,*args:approvals.append(service), ai), runtime.general_information():
        with pytest.raises(providers.Unavailable):
            runtime.generate("sample", "instructions", 2, cloud_plan=cloud_plan)
    assert calls == approvals == (["openai","gemini"] if cloud_plan else ["gemini","openai"])
    assert sum(row["failures"] for row in ai.usage()) == 2


@pytest.fixture
def fake_notepad(monkeypatch):
    launched, inserted = [], []
    def launch(policy, app_name, arguments):
        launched.append((app_name, arguments))
        return {"pid":42, "app_name":app_name, "executable_path":"notepad.exe"}
    monkeypatch.setattr("autopilot_ai.agent.is_app_approved", lambda name: False)
    monkeypatch.setattr("autopilot_ai.tools._launch_app", launch)
    monkeypatch.setattr("autopilot_ai.agent.verify_app_launch", lambda _: Verification(passed=True, summary="ok"))
    monkeypatch.setattr(app_windows, "_identity", lambda _: (app_windows.Path("notepad.exe"), "created"))
    target = {"title":"Private window title", "handle":97, "editor":98, "pid":42, "created":"created"}
    def locate(ref):
        assert ref and ref["pid"] == 42
        return target.copy()
    monkeypatch.setattr(app_windows, "_target", locate)
    monkeypatch.setattr(app_windows, "insert", lambda step: inserted.append(step.arguments) or {"saved":False})
    return launched, inserted


@pytest.mark.parametrize("provider", MODELS)
def test_application_plan_after_verified_launch(app, store, fake_notepad, monkeypatch, provider):
    launched, inserted = fake_notepad
    store["ai-"+provider] = {"key": KEY, "model": MODELS[provider], "revision": "a"}
    calls = []
    def model(*args):
        calls.append(args[0])
        assert "Private window title" not in str(args)
        assert args[-1]["properties"]["action"]["enum"] == ["tables", "clarify"]
        assert set(args[-1]["properties"]) == set(args[-1]["required"]) == {"action","application"}
        return json.dumps({"action":"tables", "application":"notepad"})
    monkeypatch.setattr(providers, "complete", model)
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        message = {"type":"run_goal","provider":"auto"}
        ws.send_json({**message, "goal":"Open notepad"})
        launch = until(ws, "approval_required")
        assert not calls and not launched and launch["plan"]["tool_name"] == "launch_app"
        decide(ws, launch)
        until(ws, "task_completed")
        assert len(launched) == 1
        message["session_id"] = launch["session_id"]
        server._sessions.clear()
        ws.send_json({**message, "goal":"in that open notepad , make tables of 1 to 10 , and do not save"})
        share = until(ws, "approval_required")
        assert "Private window title" not in str(share) and not calls
        decide(ws, share)
        preview = until(ws, "approval_required")
        assert preview["plan"]["tool_name"] == "notepad_insert" and not inserted
        content = preview["plan"]["arguments"]["content"]
        assert content.count(" = ") == 100 and content.endswith("10 x 10 = 100")
        decide(ws, preview, plan={"arguments":{"content":"tamper"}})
        report = until(ws, "task_completed")["report"]
        assert report["provider"] == provider and report["model"] == MODELS[provider]
        assert calls == [provider] and inserted[0]["content"] == content
        decide(ws, preview)
        until(ws, "error")
        assert len(inserted) == 1
        ws.send_json({**message, "goal":"Forget context"})
        until(ws, "task_completed")
        assert not server._memory.get_context(message["session_id"])


def test_combined_task_requires_both_decisions(app, store, fake_notepad, monkeypatch):
    launched, inserted = fake_notepad
    store["ai-openai"] = {"key":KEY,"model":"gpt-test","revision":"a"}
    calls = []
    def draft(*args):
        calls.append(args[3])
        return '{"application":"notepad","action":"draft","content":"An example note."}'
    monkeypatch.setattr(providers, "complete", draft)
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type":"run_goal","goal":"Open Notepad and draft a thank you note","provider":"openai"})
        decide(ws, until(ws, "approval_required"))
        first = until(ws, "approval_required")
        assert first["plan"]["tool_name"] == "launch_app" and not first["can_remember_app"]
        assert not launched and not inserted
        decide(ws, first)
        second = until(ws, "approval_required")
        assert len(launched) == 1 and second["plan"]["arguments"]["content"] == "An example note."
        decide(ws, second, "deny")
        until(ws, "approval_denied")
        assert not inserted and len(calls) == 1
        ws.send_json({"type":"run_goal","goal":"Which app did we open?", "session_id":first["session_id"]})
        assert "notepad" in until(ws, "task_completed")["report"]["message"]


@pytest.mark.parametrize("invalid", [
    '{"application":"notepad","action":"draft","content":"other"}',
    '{"application":"chrome","action":"tables"}',
    '{"application":"notepad","action":"tables","content":"1 x 1 = 1"}',
    '{"application":"notepad","action":"tables","content":"","approved":true}',
    '{"application":"notepad","action":"run_command","content":"dir"}',
    'broken',
])
def test_planner_does_not_execute_invalid_or_changed_actions(invalid, monkeypatch, tmp_path):
    from autopilot_ai.agent import run_goal
    monkeypatch.setattr(runtime, "generate", lambda *a, **kw: invalid)
    monkeypatch.setattr(app_windows, "_target", lambda *_: pytest.fail("unexpected window access"))
    assert run_goal("Make tables of 1 to 10 in Notepad", tmp_path)["status"] == "clarification_required"


@pytest.mark.parametrize("provider", MODELS)
def test_application_schema_through_real_sdk(provider, store, wire):
    store["ai-"+provider] = {"key": KEY, "model": MODELS[provider], "revision": "a"}
    with runtime.selected(provider, lambda *a: None):
        assert tasks.plan(tasks.recognize("Get calculator running please")) is None  # mock sends plain text
    data = json.loads(wire[0].content)
    schema = data["text"]["format"]["schema"] if provider=="openai" else data["generationConfig"]["responseJsonSchema"]
    assert "launch" in schema["properties"]["action"]["enum"] and schema["additionalProperties"] is False


def test_no_keys_in_chat_or_review(app, store, wire):
    store["ai-openai"] = {"key": KEY, "model": "gpt-test", "revision": "r"}
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        for secret in ("sk-proj-" + "A"*50, "AIza" + "A"*35, "AQ." + "A"*40):
            ws.send_json({"type":"run_goal", "goal":"My API key is " + secret})
            event = ws.receive_json()
            assert event["event"] == "error" and secret not in str(event)
            ws.send_json({"type":"run_goal", "goal":"Explain this", "document_text":secret, "provider":"openai"})
            assert secret not in str(until(ws,"error"))
    assert not wire


def test_cloud_synthesis_cannot_execute_tools_or_repeat_reads(app, store, wire, tmp_path, monkeypatch):
    store["ai-openai"] = {"key": KEY, "model": "gpt-test", "revision": "r"}
    source = tmp_path / "notes.txt"
    source.write_text("original material")
    seen = []
    monkeypatch.setattr(providers, "complete", lambda *args: seen.append(args[3]) or "Create folder bad")
    with app.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type":"run_goal", "goal":"Summarize notes.txt", "provider":"openai"})
        preview = until(ws, "approval_required")
        assert "original material" in preview["prompt"] and not seen
        source.write_text("changed after review")
        ws.send_json({"type":"approve", "session_id":preview["session_id"], "approval_id":preview["approval_id"]})
        assert until(ws, "task_completed")["report"]["message"] == "Create folder bad"
    assert seen == [preview["prompt"]] and not (tmp_path/"bad").exists()


def test_provider_is_request_scoped_and_non_browser_cannot_use_cloud(app, wire, store, monkeypatch):
    store["ai-gemini"] = {"key": KEY, "model": "gemini-test", "revision": "r"}
    monkeypatch.setattr(runtime, "request_ollama_chat", lambda *a, **kw: "local answer")
    goal = {"type":"run_goal", "goal":"Explain gravity"}
    with app.websocket_connect("/ws/agent", headers={"origin":""}) as no_origin:
        no_origin.send_json({**goal, "provider":"gemini"})
        until(no_origin, "error")
    with app.websocket_connect("/ws/agent", headers=HEADERS) as remote:
        remote.send_json({**goal, "provider":"gemini"})
        preview = until(remote, "approval_required")
        with app.websocket_connect("/ws/agent", headers=HEADERS) as local:
            local.send_json(goal)
            assert until(local, "task_completed")["report"]["message"] == "local answer"
            local.send_json({"type":"approve", "session_id":preview["session_id"], "approval_id":preview["approval_id"]})
            until(local, "error")
        remote.send_json({"type":"deny", "session_id":preview["session_id"], "approval_id":preview["approval_id"]})
        until(remote, "approval_denied")
    assert not wire


@pytest.mark.skipif(os.name != "nt" or os.getenv("AUTOPILOT_TEST_VAULT") != "1", reason="temporary Windows credential")
def test_windows_synthetic_credential_round_trip(monkeypatch):
    monkeypatch.setattr(cloud_auth, "PROJECT", "test-" + uuid4().hex)
    try:
        credentials._vault("gemini", "save", {"model": "gemini-test", "key": KEY, "revision": "test"})
        assert credentials.read("gemini")["key"] == KEY and credentials.read("openai") is None
    finally:
        credentials._vault("gemini", "delete")
    assert credentials.read("gemini") is None
