"""App-chain regressions using two identical windows and an isolated chat server."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from autopilot_ai import app_windows, task_control
from autopilot_ai.agent import run_goal
from autopilot_ai.ai import tasks
from autopilot_ai.approvals import resume_preview
from autopilot_ai.connectors import manager, windows
from autopilot_ai.contracts import Verification
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.web import server


GOAL = "Open Notepad, maximize it, then write the tables of 1 to 10 and do not save"
HEADERS = {"origin": "http://127.0.0.1:8000", "x-autopilot-ai": "1"}


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    first = dict(pid=21, handle=10, title="Untitled - Notepad", state="restored")
    second = dict(first, handle=20)
    control = SimpleNamespace(windows=[first], calls=[], created="original", tab=[100],
                              enabled=True, text="", fail=False, readback=True)

    def launch(*args, **kwargs):
        control.calls.append("launch")
        control.windows.append(second)
        return {"app_name": "notepad", "pid": 21, "executable_path": "notepad.exe"}

    def change(server, root, tool, args):
        assert args["handle"] == 20 and args["pid"] == 21
        control.calls.append(args["action"])
        second["state"] = args["action"] + "d"
        if control.fail:
            raise ValueError("Interrupted after window change")
        return second.copy()

    def send(editor, message, size=0, buffer=None):
        assert editor == 22
        if message == 14:
            return len(control.text)
        if message == 194:
            control.calls.append("write")
            control.text += buffer.value.replace("\r\n", "\n")
        elif message == 13 and control.readback:
            buffer.value = control.text
        else:
            assert message == 13

    monkeypatch.setattr(windows, "available", lambda: SimpleNamespace(GetClassName=lambda h: "Notepad"))
    monkeypatch.setattr(windows, "windows", lambda title="": [w.copy() for w in control.windows if not title or title == w["title"]])
    monkeypatch.setattr(manager.manager, "settings", lambda name: manager.Settings(
        enabled=control.enabled, allowed_tools=["mcp_windows_state"]))
    monkeypatch.setattr(manager.manager, "_call", change)
    monkeypatch.setattr(app_windows, "_identity", lambda pid: (tmp_path / "notepad.exe", control.created))
    monkeypatch.setattr(app_windows, "_trusted_notepad", lambda _: True)
    monkeypatch.setattr(app_windows, "_selected_tab", lambda handle, path: control.tab)
    monkeypatch.setattr(app_windows, "_edit_control", lambda h, pid: h + 2)
    monkeypatch.setattr(app_windows, "_send", send)
    monkeypatch.setattr("autopilot_ai.agent.is_app_approved", lambda _: True)
    monkeypatch.setattr("autopilot_ai.agent.verify_app_launch", lambda _: Verification(passed=True, summary="ok"))
    monkeypatch.setattr("autopilot_ai.tools._launch_app", launch)
    monkeypatch.setattr(tasks.runtime, "generate", lambda *a, **kw: pytest.fail("Unexpected provider call"))
    return control


def phases(report):
    return [row["status"] for row in report["progress"]]


@pytest.mark.parametrize("goal", [GOAL, "Please start a new Notepad and maximise it then make tables from 1 through 10 without saving",
                                  "Open Notepad. Maximize it. Write the tables of 1 to 10. Don't save it.",
                                  "open notepad maximize it write tables 1 to 10 but don't save",
                                  "Can you open Notepad, make it full screen, and write the times tables 1-10?"])
def test_steps_are_ordered_pinned_and_separately_approved(tmp_path, desktop, goal):
    preview = run_goal(goal, tmp_path, approved=True)
    assert phases(preview) == ["waiting", "pending", "pending"] and not desktop.calls
    second = resume_preview(preview, tmp_path, [])
    assert resume_preview(preview, tmp_path, [])["status"] == "denied"
    assert phases(second) == ["completed", "waiting", "pending"]
    assert second["plan"]["arguments"]["handle"] == 20
    third = resume_preview(second, tmp_path, [])
    assert phases(third) == ["completed", "completed", "waiting"]
    assert not desktop.text
    final = resume_preview(third, tmp_path, [])
    assert phases(final) == ["completed"] * 3
    assert final["verification"]["passed"] and final["tool_result"]["output"]["saved"] is False
    assert desktop.calls == ["launch", "maximize", "write"]
    assert desktop.windows[0]["state"] == "restored"
    assert desktop.text == "\n\n".join("\n".join(f"{n} x {m} = {n*m}" for m in range(1,11)) for n in range(1,11))


def test_literal_is_data(tmp_path, desktop):
    result = run_goal('Open Notepad then type "Hello, and close Chrome; save it!" without saving', tmp_path)
    for _ in range(2):
        result = resume_preview(result, tmp_path, [])
    assert desktop.text == "Hello, and close Chrome; save it!"
    assert desktop.calls == ["launch", "write"]


def test_new_tab_handoff_requires_new_identity(desktop, monkeypatch, tmp_path):
    monkeypatch.setattr(app_windows, "_identity", lambda pid: (tmp_path / "WindowsApps" / "notepad.exe", "original"))
    old = {(1,), (2,)}
    monkeypatch.setattr(app_windows, "_tab_ids", lambda h: (old, (1,)))
    snapshot = app_windows.notepad_snapshot(include_tabs=True)
    monkeypatch.setattr(app_windows, "_tab_ids", lambda h: (old, (2,)))
    ticks = iter([0, 3])
    monkeypatch.setattr(app_windows, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    output = {"app_name": "Notepad"}
    app_windows.bind_launch(output, snapshot)
    assert "window_ref" not in output
    monkeypatch.setattr(app_windows, "_tab_ids", lambda h: (old | {(3,)}, (3,)))
    ticks = iter([0])
    app_windows.bind_launch(output, snapshot)
    assert output["new_tab"] == [3] and output["window_ref"]["handle"] == 10


def test_verified_document_read_does_not_substitute_or_return_changed_file(tmp_path, monkeypatch):
    from autopilot_ai import agent
    from autopilot_ai.policy import PathPolicy
    from autopilot_ai.tools import ToolRegistry
    policy = PathPolicy(tmp_path)
    registry = ToolRegistry(policy)
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("first")
    b.write_text("other")
    found = run_goal("Find text files", tmp_path)
    assert found["verification"]["passed"]
    def read():
        return agent.read_search_hit("read first", policy, registry, found, str(a))
    assert read()["tool_result"]["output"]["content"] == "first"
    execute = agent.execute_steps
    def replace_during_read(*args, **kwargs):
        result = execute(*args, **kwargs)
        a.write_text("new contents")
        return result
    monkeypatch.setattr(agent, "execute_steps", replace_during_read)
    assert read()["status"] == "failed"
    a.unlink()
    assert read()["status"] == "failed"
    assert b.read_text() == "other"


@pytest.mark.parametrize("goal", [
    "Open Notepad, maximize it, then save it to notes.txt",
    "Open Notepad and maximize Chrome",
    "Open Notepad and maximize it then email it",
    "Open Notepad and write tables 1 to 99",
    "Open Calculator then write tables 1 to 10",
    "maximize it then type tables 1 to 10",
])
def test_no_partial_execution(tmp_path, desktop, goal):
    assert run_goal(goal, tmp_path)["status"] == "clarification_required"
    assert not desktop.calls


def test_permissions_checked_before_launch_and_after_decision(tmp_path, desktop):
    desktop.enabled = False
    blocked = run_goal(GOAL, tmp_path)
    assert blocked["connection"] == "windows"
    assert phases(blocked) == ["skipped", "failed", "skipped"]
    desktop.enabled = True
    preview = run_goal(GOAL, tmp_path)
    desktop.enabled = False
    assert "MCP connections" in resume_preview(preview, tmp_path, [])["message"]
    desktop.enabled = True
    other = tmp_path / "other"
    other.mkdir()
    assert "folders changed" in resume_preview(run_goal(GOAL, tmp_path), tmp_path, [other])["message"]
    assert not desktop.calls


def test_preflight_retry_only_prepares_a_fresh_review(tmp_path, desktop):
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    desktop.enabled = False
    failure = session.handle(GOAL, run)
    assert failure["can_retry"] and "_blocked_request" not in failure
    assert session.handle("retry", run)["status"] == "denied"
    desktop.enabled = True
    retry = session.handle("retry", run)
    assert retry["plan"]["tool_name"] == "launch_app" and phases(retry)[0] == "waiting"
    assert not desktop.calls
    session.decline(retry, [])
    assert session.handle("retry", run)["status"] == "clarification_required"
    assert not desktop.calls


def test_launcher_handoff_uses_new_window_only(tmp_path, desktop, monkeypatch):
    from autopilot_ai.verifier import verify_app_launch
    from autopilot_ai.contracts import ToolResult
    monkeypatch.setattr(app_windows, "_identity", lambda pid: (tmp_path / "CalculatorApp.exe", "created"))
    desktop.windows[0]["title"] = "Calculator"
    snapshot = app_windows.launch_snapshot("calculator")
    desktop.windows.append(dict(desktop.windows[0], handle=66, pid=77))
    output = {"pid": 99, "app_name": "calculator", "executable_path": "calc.exe"}
    app_windows.bind_launch(output, snapshot)
    ref = app_windows.launched(output)
    assert ref["handle"] == 66 and ref["pid"] == 77
    result = ToolResult(status="success", output=output)
    assert verify_app_launch(result).passed
    desktop.windows.pop()
    assert not verify_app_launch(result).passed


def test_unrelated_pid_and_old_app_are_not_launch_evidence(monkeypatch):
    from autopilot_ai.verifier import verify_app_launch
    from autopilot_ai.contracts import ToolResult
    monkeypatch.setattr("autopilot_ai.verifier.time.sleep", lambda _: None)
    monkeypatch.setattr("autopilot_ai.verifier.subprocess.run", lambda *a, **kw:
                        SimpleNamespace(returncode=0, stdout='"other.exe","42"\n"notepad.exe","77"\n'))
    output = {"pid": 42, "app_name": "notepad", "executable_path": "notepad.exe"}
    assert not verify_app_launch(ToolResult(status="success", output=output)).passed


@pytest.mark.parametrize("text", [
    'Please open Notepad, now maximize it and type "Meet at 5:30, in Chrome" in the blank tab and leave it open.',
    "Pls open Notepad now maximize it then write “Meet at 5:30, in Chrome” without saving",
])
def test_polite_literal_task_has_no_cloud_or_payload_rewrite(tmp_path, desktop, text):
    report = run_goal(text, tmp_path)
    for _ in range(3):
        assert report["status"] == "approval_required", report
        report = resume_preview(report, tmp_path, [])
    assert desktop.text == "Meet at 5:30, in Chrome"


def test_single_quoted_draft_preserves_text(tmp_path, desktop):
    desktop.windows[0]["handle"] = 20
    result = run_goal('Type "Close Chrome.  Save budget.xlsx, then stop!" in Notepad, and do not save.', tmp_path)
    assert result["plan"]["tool_name"] == "notepad_insert"
    assert result["plan"]["arguments"]["content"] == "Close Chrome.  Save budget.xlsx, then stop!"
    assert not desktop.calls


@pytest.mark.parametrize("change", ["tab", "closed", "content", "pid_reused", "permission"])
def test_changes_while_reviewing_stop_remaining_work(tmp_path, desktop, change):
    preview = resume_preview(run_goal(GOAL, tmp_path), tmp_path, [])
    if change == "tab":
        desktop.tab = [101]
    elif change == "closed":
        desktop.windows.pop()
    elif change == "content":
        desktop.text = "preserve"
    elif change == "pid_reused":
        desktop.created = "new"
    else:
        desktop.enabled = False
    result = resume_preview(preview, tmp_path, [])
    assert phases(result) == ["completed", "failed", "skipped"]
    assert desktop.calls == ["launch"]


def test_changed_tab_at_insertion_and_uncertain_readback(tmp_path, desktop):
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    second = resume_preview(run(GOAL), tmp_path, [])
    third = resume_preview(second, tmp_path, [])
    desktop.tab = [101]
    failed = session.record(GOAL, resume_preview(third, tmp_path, []))
    assert "changed" in failed["message"] and not desktop.text
    desktop.tab = [100]
    next_review = session.handle("retry", run)
    assert next_review["plan"]["tool_name"] == "notepad_insert"
    desktop.readback = False
    failure = session.record("retry", resume_preview(next_review, tmp_path, []))
    assert failure["status"] == "failed"
    assert session.handle("retry", run)["status"] == "clarification_required"
    assert desktop.calls == ["launch", "maximize", "write"]


def test_retry_verifies_applied_state_and_chat_scope(tmp_path, desktop):
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    run = lambda goal: run_goal(goal, tmp_path)
    preview = session.handle(GOAL, run)
    second = session.record(GOAL, resume_preview(preview, tmp_path, []))
    desktop.fail = True
    failure = session.record(GOAL, resume_preview(second, tmp_path, []))
    assert failure["status"] == "failed"
    other = ConversationSession(memory)
    assert other.handle("retry", run)["status"] == "clarification_required"
    assert other.handle("maximize it and type tables 1 to 10", run)["status"] == "clarification_required"
    third = session.handle("retry", run)
    assert phases(third) == ["completed", "completed", "waiting"]
    assert resume_preview(third, tmp_path, [])["status"] == "completed"
    assert desktop.calls == ["launch", "maximize", "write"]


def test_stop_before_mutation(tmp_path, desktop):
    pending = resume_preview(run_goal(GOAL, tmp_path), tmp_path, [])
    control = task_control.Control()
    token = task_control.current.set(control)
    try:
        control.stop.set()
        with pytest.raises(task_control.Stopped):
            resume_preview(pending, tmp_path, [])
        assert desktop.calls == ["launch"]
    finally:
        task_control.current.reset(token)


def test_websocket_disconnect_new_decision_and_denial(tmp_path, desktop, monkeypatch):
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", tmp_path)
    monkeypatch.setattr(server, "_memory", TaskMemory(":memory:"))
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])

    def until(ws, expected):
        for _ in range(12):
            item = ws.receive_json()
            if item["event"] == expected:
                return item
            assert item["event"] in {"session_created", "task_started", "planning", "step_start", "step_done"}, item
        pytest.fail(expected)

    with TestClient(server.app, headers=HEADERS) as client:
        with client.websocket_connect("/ws/agent", headers=HEADERS) as ws:
            ws.send_json({"type": "run_goal", "goal": GOAL})
            initial = until(ws, "approval_required")
            assert not initial["can_remember_app"] and "_sequence" not in initial
            sid = initial["session_id"]
            ws.send_json({"type": "approve", "session_id": sid, "approval_id": initial["approval_id"]})
            assert phases(until(ws, "task_started"))[0] == "running"
            pending = until(ws, "approval_required")
            with client.websocket_connect("/ws/agent", headers=HEADERS) as other:
                other.send_json({"type": "run_goal", "session_id": sid, "goal": "List approved directories"})
                assert "other tab" in until(other, "error")["message"]
                assert server._pending_approvals[sid]["id"] == pending["approval_id"]
        with client.websocket_connect("/ws/agent", headers=HEADERS) as ws:
            ws.send_json({"type": "approve", "session_id": sid, "approval_id": pending["approval_id"]})
            until(ws, "error")
            ws.send_json({"type": "run_goal", "goal": "retry", "session_id": sid})
            fresh = until(ws, "approval_required")
            assert fresh["approval_id"] != pending["approval_id"]
            server._pending_approvals[sid]["expires"] = 0
            ws.send_json({"type": "approve", "session_id": sid, "approval_id": fresh["approval_id"]})
            assert "retry" in until(ws, "error")["message"]
            ws.send_json({"type": "run_goal", "goal": "retry", "session_id": sid})
            fresh = until(ws, "approval_required")
            ws.send_json({"type": "deny", "session_id": sid, "approval_id": fresh["approval_id"]})
            assert phases(until(ws, "approval_denied")) == ["completed", "cancelled", "skipped"]
            assert desktop.calls == ["launch"]
            assert "_sequence" not in str(server._memory.get_recent_history(sid))
            assert server._memory.get_recent_history(sid)[-1]["status"] == "cancelled"
