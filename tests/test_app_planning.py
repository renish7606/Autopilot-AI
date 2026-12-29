"""Planner boundaries, local shortcuts and stale editor checks. Never touch real user windows."""

from types import SimpleNamespace

import pytest

from autopilot_ai import app_windows
from autopilot_ai.agent import run_goal
from autopilot_ai.ai import runtime, tasks
from autopilot_ai.approvals import resume_preview
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory


REF = {"name":"notepad", "pid":100, "created":"one"}


@pytest.fixture
def editor(monkeypatch):
    windows = [{"handle":111, "pid":100, "title":"Untitled"}]
    state = {"created":"one", "editor":112, "length":0}
    monkeypatch.setattr(app_windows.windows, "windows", lambda title="": [w for w in windows if not title or w["title"] == title])
    monkeypatch.setattr(app_windows.windows, "available", lambda: SimpleNamespace(GetClassName=lambda h: "Notepad"))
    monkeypatch.setattr(app_windows, "_identity", lambda pid: ("notepad.exe",state["created"]))
    monkeypatch.setattr(app_windows, "_trusted_notepad", lambda path: path == "notepad.exe")
    monkeypatch.setattr(app_windows, "_edit_control", lambda handle, pid: state["editor"])
    def send(editor, message, *args):
        assert message == 14, "unexpected attempt to modify the editor"
        return state["length"]
    monkeypatch.setattr(app_windows, "_send", send)
    return windows, state


@pytest.mark.parametrize("change", ["title","handle","pid","editor","created","length"])
def test_notepad_revalidates_before_any_input(tmp_path, editor, change):
    windows, state = editor
    preview = run_goal("make tables of 1 to 10 in notepad", tmp_path)
    assert preview["status"] == "approval_required"
    assert preview["plan"]["arguments"]["content"].count(" = ") == 100
    if change in state:
        state[change] = "two" if change == "created" else 123
    else:
        windows[0][change] = "Another tab" if change == "title" else 123
    assert resume_preview(preview, tmp_path, [])["status"] == "failed"


def test_multiple_windows_occupied_tab_and_pid_reuse(tmp_path, editor):
    windows, state = editor
    windows.append({"handle":222, "pid":200, "title":"Other"})
    assert app_windows.preview("test", [], "abc")["status"] == "clarification_required"
    assert app_windows.preview("test", [], "abc", REF)["plan"]["arguments"]["handle"] == 111
    state["length"] = 25
    assert "blank" in app_windows.preview("test", [], "abc", REF)["question"]
    state.update(length=0, created="reused")
    assert app_windows.preview("test", [], "abc", REF)["status"] == "clarification_required"
    assert app_windows.preview("test", [], "\x00")["status"] == "denied"
    assert app_windows.preview("test", [], "a"*6001)["status"] == "denied"
    assert app_windows.preview("test", [], "abc", {**REF, "created":""})["status"] == "clarification_required"


def test_missing_window_offers_launch_but_never_replaces_remembered_target(tmp_path, editor):
    editor[0].clear()
    launch = run_goal("Make tables from 1 to 10 in Notepad", tmp_path)
    assert launch["status"] == "approval_required" and launch["plan"]["tool_name"] == "launch_app"
    assert launch["notepad_draft"].endswith("10 x 10 = 100")
    assert run_goal(tasks.recognize("Make tables from 1 to 10 in it", REF), tmp_path)["status"] == "clarification_required"


def test_notepad_handoff_records_window_even_if_launcher_is_alive(tmp_path, editor, monkeypatch):
    windows, _ = editor
    before = app_windows.notepad_snapshot()
    windows.append({"handle":222, "pid":100, "title":"Second"})
    launch = {"pid":999, "app_name":"Notepad", "executable_path":"notepad.exe"}
    app_windows.bind_launch(launch, before)
    ref = app_windows.launched(launch)
    assert ref == {**REF, "handle":222}
    assert app_windows.remembered_window(ref)["handle"] == 222
    assert app_windows._target(ref)["handle"] == 222
    assert app_windows.preview("test", [], "abc")["status"] == "clarification_required"
    monkeypatch.setattr(app_windows, "_edit_control", lambda handle, pid: handle + 1)
    monkeypatch.setattr(app_windows, "_send", lambda editor, msg: 426 if editor == 112 else 0)
    assert app_windows._target(None)["editor"] == 223
    windows.pop()
    assert app_windows.preview("test", [], "abc", ref)["status"] == "clarification_required"


def test_memory_is_per_session_and_only_after_verification(monkeypatch):
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    monkeypatch.setattr(app_windows, "launched", lambda data: REF)
    report = {"goal":"Open Notepad", "status":"completed", "plan":{"tool_name":"launch_app"},
              "tool_result":{"status":"success", "output":{}}, "verification":{"passed":False}}
    session.record("Open Notepad", report)
    assert "app" not in memory.get_context(session.session_id)
    report["verification"]["passed"] = True
    session.record("Open Notepad", report)
    session.handle("unrelated", lambda _: {"status":"answered","message":"ok"})
    restored = ConversationSession(memory, session.session_id)
    assert "notepad" in restored.handle("Show context", None)["message"]
    assert "notepad" not in ConversationSession(memory).handle("Show context", None)["message"]
    captured = []
    restored.handle("make tables of 1 to 10", lambda req: captured.append(req) or {"status":"answered"})
    assert captured[0].previous == REF
    restored.handle("Forget context", None)
    assert not memory.get_context(restored.session_id)


def test_window_plan_uses_exact_process_and_existing_permissions(editor, tmp_path, monkeypatch):
    from autopilot_ai.connectors import manager
    from autopilot_ai.policy import PathPolicy
    isolated = manager.Manager(tmp_path / "connections")
    monkeypatch.setattr(manager, "manager", isolated)
    request = tasks.recognize("bring it to the front", REF)
    blocked = run_goal(request, tmp_path)
    assert blocked["status"] == "denied" and blocked["connection"] == "windows"
    isolated.configure("windows", manager.Settings(enabled=True, allowed_tools=["mcp_windows_state"]), PathPolicy(tmp_path))
    preview = run_goal(request, tmp_path)
    assert preview["status"] == "approval_required"
    assert preview["plan"]["arguments"] == {"action":"focus", "title":"Untitled", "pid":100, "handle":111}
    editor[1]["created"] = "other"
    assert run_goal(request, tmp_path)["status"] == "clarification_required"


def test_model_interprets_unfamiliar_request_only_inside_app_scope(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "generate", lambda *a, **kw: '{"action":"launch","application":"calculator"}')
    monkeypatch.setattr("autopilot_ai.agent.is_app_approved", lambda *_: True)
    report = run_goal("Could you get calculator running for me?", tmp_path)
    assert report["status"] == "approval_required"
    assert report["plan"]["arguments"] == {"app_name":"calculator","arguments":[]}
    assert resume_preview(report, tmp_path, [], remember_app=True)["status"] == "denied"
    assert tasks.plan(tasks.recognize("Bring that window to me", REF)) is None


@pytest.mark.parametrize("text", [
    'Type text "open Notepad and write me a story"', "Run echo minimize Notepad", "Read notepad.txt",
    "Explain how to use Notepad", "Create folder notepad", "Search for Notepad files",
    "List files in Notepad", "Open Notepad", 'Minimize window "Notepad"', "Find downloaded PDFs",
])
def test_existing_commands_stay_on_direct_path(text):
    assert tasks.recognize(text, REF) is None


@pytest.mark.parametrize("text", ["Don't minimize Notepad", "Do not maximize it", "Never restore Notepad"])
def test_negative_requests_do_not_propose_window_changes(text, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "generate", lambda *a, **kw: pytest.fail("unexpected model call"))
    assert run_goal(tasks.recognize(text, REF), tmp_path)["status"] == "clarification_required"


def test_clear_window_followup_does_not_need_cloud(tmp_path, editor, monkeypatch):
    from autopilot_ai.connectors import manager
    monkeypatch.setattr(runtime, "generate", lambda *a, **kw: pytest.fail("unexpected provider call"))
    monkeypatch.setattr(manager.manager, "settings", lambda _: manager.Settings(
        enabled=True, allowed_tools=["mcp_windows_state"]))
    preview = run_goal(tasks.recognize("Could you maximise it?", REF), tmp_path)
    assert preview["status"] == "approval_required"
    assert preview["plan"]["arguments"]["handle"] == 111
