"""Exercise the browser protocol, including exact resumption and replay protection."""

import pytest
from fastapi.testclient import TestClient

from autopilot_ai.memory import TaskMemory
from autopilot_ai.web import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", tmp_path)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    monkeypatch.setattr(server, "_memory", TaskMemory(":memory:"))
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setattr(server, "_pending_approvals", {})
    with TestClient(server.app) as client:
        yield client


def receive(ws):
    for _ in range(40):
        event = ws.receive_json()
        if event["event"] not in {"session_created", "task_started", "planning", "step_start", "step_done"}:
            return event
    pytest.fail("Missing terminal task event")


def preview(ws, goal="Create folder original"):
    ws.send_json({"type": "run_goal", "goal": goal})
    result = receive(ws)
    assert result["event"] == "approval_required", result
    return {"type": "approve", "session_id": result["session_id"], "approval_id": result["approval_id"]}


def test_approval_is_single_use_and_never_replans(client, tmp_path, monkeypatch):
    with client.websocket_connect("/ws/agent") as ws:
        ws.send_json({"type": "run_goal", "goal": "Create folder original", "approved": True})
        assert receive(ws)["event"] == "error"
        assert not (tmp_path / "original").exists()
        decision = preview(ws)
        monkeypatch.setattr(server, "run_goal", lambda *a, **kw: pytest.fail("replanned"))
        ws.send_json({**decision, "approval_id": "wrong"})
        assert receive(ws)["event"] == "error"
        ws.send_json({**decision, "goal": "Create folder changed", "plan": {"arguments": {"path": "changed"}}})
        assert receive(ws)["report"]["status"] == "completed"
        assert (tmp_path / "original").is_dir()
        assert not (tmp_path / "changed").exists()
        ws.send_json(decision)
        assert receive(ws)["event"] == "error"


def test_deny_disconnect_expiry_and_foreign_connection(client, tmp_path):
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws)
        with client.websocket_connect("/ws/agent") as other:
            other.send_json(decision)
            assert receive(other)["event"] == "error"
        ws.send_json({**decision, "type": "deny"})
        assert receive(ws)["event"] == "approval_denied"
        ws.send_json(decision)
        assert receive(ws)["event"] == "error"
        decision = preview(ws)
        server._pending_approvals[decision["session_id"]]["expires"] = 0
        ws.send_json(decision)
        assert "expired" in receive(ws)["message"]
        preview(ws)
    assert not server._pending_approvals
    assert not (tmp_path / "original").exists()


def test_each_change_needs_its_own_approval(client, tmp_path):
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws, "Create folder first then create folder second")
        ws.send_json(decision)
        second = receive(ws)
        assert second["event"] == "approval_required"
        assert second["approval_id"] != decision["approval_id"]
        assert (tmp_path / "first").is_dir()
        assert not (tmp_path / "second").exists()
        ws.send_json({**decision, "approval_id": second["approval_id"]})
        assert receive(ws)["report"]["status"] == "completed"
        assert (tmp_path / "second").is_dir()


@pytest.mark.parametrize("changed", [True, False])
def test_approved_batch_is_frozen(client, tmp_path, changed):
    folder = tmp_path / "reports"
    folder.mkdir()
    original = folder / "one.txt"
    original.write_text("payment")
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws, "Find text files in reports, check which ones mention payment, and copy them to selected")
        (folder / "later.txt").write_text("payment")
        if changed:
            original.write_text("different")
        ws.send_json(decision)
        result = receive(ws)
        dest = tmp_path / "selected"
        if changed:
            assert result["report"]["status"] == "denied"
            assert not dest.exists()
        else:
            assert result["report"]["status"] == "completed"
            assert [p.name for p in dest.iterdir()] == ["one.txt"]


def test_changed_permissions_invalidate_preview(client, tmp_path, monkeypatch):
    additional = tmp_path / "secondary"
    additional.mkdir()
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws)
        monkeypatch.setattr(server, "load_approved_dirs", lambda: [additional])
        ws.send_json(decision)
        assert receive(ws)["report"]["status"] == "denied"
        assert not (tmp_path / "original").exists()


@pytest.mark.parametrize("remember", [True, False])
def test_launch_permission_is_explicit(client, monkeypatch, remember):
    from autopilot_ai import agent, approvals
    from autopilot_ai.contracts import ToolResult, Verification
    saved = []
    monkeypatch.setattr(agent, "is_app_approved", lambda app: False)
    monkeypatch.setattr(agent.ToolRegistry, "execute", lambda *a: ToolResult(status="success"))
    monkeypatch.setattr(agent, "verify_app_launch", lambda r: Verification(passed=True, summary="OK"))
    monkeypatch.setattr(approvals, "approve_app", saved.append)
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws, "Open Notepad")
        ws.send_json({**decision, "remember_app": remember})
        assert receive(ws)["report"]["status"] == "completed"
        assert saved == (["Notepad"] if remember else [])


def test_graph_approval_uses_validated_arguments_once(client, tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_ollama import ChatOllama

    calls = []
    def respond(self, messages, config=None, **kwargs):
        calls.append(messages)
        return AIMessage(content="", tool_calls=[{"id": "create", "name": "create_directory",
                                                  "args": {"path": "original"}}])
    monkeypatch.setattr(ChatOllama, "invoke", respond)
    with client.websocket_connect("/ws/agent") as ws:
        ws.send_json({"type": "run_goal", "goal": "Create folder original", "planner": "langgraph"})
        pending = receive(ws)
        assert pending["event"] == "approval_required", pending
        assert not (tmp_path / "original").exists()
        ws.send_json({"type": "approve", "session_id": pending["session_id"], "approval_id": pending["approval_id"]})
        assert receive(ws)["report"]["status"] == "completed"
        assert len(calls) == 1
        assert (tmp_path / "original").is_dir()


def test_overwrite_refuses_a_changed_file(client, tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("before")
    with client.websocket_connect("/ws/agent") as ws:
        decision = preview(ws, "Overwrite file notes.txt with content reviewed")
        target.write_text("later user edit")
        ws.send_json(decision)
        assert receive(ws)["report"]["status"] == "denied"
        assert target.read_text() == "later user edit"
