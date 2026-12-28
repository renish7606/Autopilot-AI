import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from autopilot_ai import routines, task_control
from autopilot_ai.memory import TaskMemory
from autopilot_ai.web import server
from scripts import launch_windows


HEADERS = {"origin": "http://127.0.0.1:8000", "x-autopilot-action": "1"}


def test_workspace_example_and_history_status(dashboard, monkeypatch):
    workspace = server.DEFAULT_WORKSPACE
    other = workspace.parent / "other"
    other.mkdir()
    (other / "other.txt").write_text("other")
    (workspace / "here.txt").write_text("here")
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [other])
    with dashboard.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type": "run_goal", "goal": "List Approved directories"})
        sid = until(ws, "session_created")["session_id"]
        message = until(ws, "task_completed")["report"]["message"]
        assert str(workspace) in message and str(other) in message
        ws.send_json({"type": "run_goal", "session_id": sid,
                      "goal": "Show files or search filenames in the approved workspace"})
        report = until(ws, "task_completed")["report"]
        assert report["plan"]["tool_name"] == "list_directory"
        assert [item["name"] for item in report["tool_result"]["output"]["items"]] == ["here.txt"]
        assert report["verification"]["passed"]
    server._memory.record_step(sid, "Find files", "search_files", "success", "Incomplete",
                               {"verification": {"passed": False},
                                "tool_result": {"status": "success", "output": {"complete": False}}})
    saved = dashboard.get(f"/api/sessions/{sid}/history").json()["history"]
    assert saved[-1]["status"] == "partially_completed"


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    memory = TaskMemory(tmp_path / "data/autopilot_memory.db")
    monkeypatch.setattr(server, "_memory", memory)
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    for key in ("_sessions", "_pending_approvals", "_running"):
        monkeypatch.setattr(server, key, {})
    monkeypatch.setattr(server, "_active_sessions", set())
    with TestClient(server.app, headers=HEADERS) as client:
        yield client


def until(ws, name):
    while True:
        event = ws.receive_json()
        if event["event"] == name:
            return event
        assert event["event"] not in ("task_completed", "approval_required", "task_failed",
                                       "error", "clarification", "approval_denied"), event


def decide(ws, review, action):
    ws.send_json({"type": action, "session_id": review["session_id"], "approval_id": review["approval_id"]})


def test_pause_resume_new_inputs_and_history(dashboard):
    client = dashboard
    assert client.post("/api/routines", json={"operation": "list"}, headers={"origin": "https://other"}).status_code == 403
    with client.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type": "run_goal", "goal": "Create folder Reports", "planner": "heuristic"})
        preview = until(ws, "approval_required")
        sid = preview["session_id"]
        manage = f"/api/sessions/{sid}/manage"
        clear = {"operation": "clear", "confirm": True}
        decide(ws, preview, "pause")
        paused = until(ws, "approval_required")
        assert paused["paused"] and not (server.DEFAULT_WORKSPACE / "Reports").exists()
        assert client.post(manage, json=clear).status_code == 409
        decide(ws, paused, "resume")
        resumed = until(ws, "approval_required")
        assert len({r["approval_id"] for r in (preview, paused, resumed)}) == 3
        decide(ws, preview, "approve")
        until(ws, "error")
        decide(ws, resumed, "approve")
        until(ws, "task_completed")
        assert (server.DEFAULT_WORKSPACE / "Reports").is_dir()
        library = client.post("/api/routines", json={"operation": "list", "session": sid}).json()
        save = dict(operation="save", source=library["available"][0]["source"], session=sid, name="Weekly")
        assert client.post("/api/routines", json={**save, "session": "elsewhere"}).status_code == 400
        assert client.post("/api/routines", json={**save, "approved": True}).status_code == 400
        saved = client.post("/api/routines", json=save).json()["saved"]
        assert "Reports" not in json.dumps(saved) and "approval_id" not in json.dumps(saved)
        routine = {"id": saved[0]["id"], "inputs": {"path": "Second"}}
        request = {"type": "run_goal", "session_id": sid, "routine": routine}
        ws.send_json({**request, "approved": True})
        until(ws, "error")
        ws.send_json(request)
        review = until(ws, "approval_required")
        assert "Second" in review["resolved_path"]
        decide(ws, review, "deny")
        until(ws, "approval_denied")
        assert not (server.DEFAULT_WORKSPACE / "Second").exists()
        ws.send_json(request)
        decide(ws, until(ws, "approval_required"), "approve")
        until(ws, "task_completed")
        assert (server.DEFAULT_WORKSPACE / "Second").is_dir()
        (server.DEFAULT_WORKSPACE / "notes.txt").write_text("notes")
        ws.send_json({"type": "run_goal", "session_id": sid, "goal": "Find text files", "planner": "heuristic"})
        until(ws, "task_completed")
        memory = server._memory
        assert memory.get_context(sid)
        with memory.ai.measure("ollama", "local", memory.ai.preferences()):
            pass
        usage = memory.ai.usage()
        assert client.post(manage, json={"operation": "forget", "confirm": True}).is_success
        assert not memory.get_context(sid) and memory.get_recent_history(sid)
        assert sid not in server._sessions
        assert client.post(manage, json={"operation": "clear"}).status_code == 400
        assert client.post(manage, json=clear).is_success
        assert not memory.has_session(sid) and not memory.get_recent_history(sid)
        assert memory.routines.list() == saved and memory.ai.usage() == usage
        assert client.post("/api/routines", json=dict(operation="remove", session=None, id=routine["id"])).is_success
        with pytest.raises(ValueError):
            memory.routines.prepare(routine)


def test_stop_only_current_turn(dashboard, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        task_control.checkpoint()
        pytest.fail("Second step must not run")

    monkeypatch.setattr(server, "run_goal", blocked)
    with dashboard.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type": "run_goal", "goal": "List files in workspace"})
        task = until(ws, "task_started")
        sid = task["session_id"]
        manage = f"/api/sessions/{sid}/manage"
        assert started.wait(5)
        try:
            assert dashboard.post(manage, json=dict(operation="stop", control_id="old")).status_code == 409
            assert dashboard.post(manage, json=dict(operation="stop", control_id=task["control_id"])).is_success
        finally:
            release.set()
        assert until(ws, "task_failed")["report"]["status"] == "cancelled"
        assert sid not in server._active_sessions


def test_history_upgrade_backup_and_restart(tmp_path):
    db = tmp_path / "data/autopilot_memory.db"
    memory = TaskMemory(db)
    sid = memory.create_session()
    memory.record_step(sid, "Find files", "search_files", "success", "ok",
                       {"verification": {"passed": True}}, {"selection": "a"})
    with memory._connect() as connection:
        connection.execute("DROP TABLE routines")
    snapshot = launch_windows.backup(tmp_path)
    upgraded = TaskMemory(db)
    op = upgraded.routines.available(sid)[0]
    upgraded.routines.save(sid, op["source"], "Find records")
    with pytest.raises(RuntimeError):
        with upgraded._connect() as connection:
            connection.execute("DELETE FROM routines")
            raise RuntimeError("Interrupted update")
    restarted = TaskMemory(db)
    assert restarted.routines.list()[0]["name"] == "Find records"
    assert restarted.get_context(sid) == TaskMemory(snapshot).get_context(sid) == {"selection": "a"}
    assert restarted.get_recent_history(sid) == memory.get_recent_history(sid)


def test_launcher_fresh_install_and_offline_restart(tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(launch_windows.shutil, "which", lambda _: "npm.cmd")
    monkeypatch.setattr(launch_windows.subprocess, "run",
                        lambda command, **kw: commands.append(command) or SimpleNamespace(returncode=0))
    monkeypatch.setattr("builtins.input", lambda _: "y")
    python = launch_windows.prepare(tmp_path)
    assert [cmd[2] for cmd in commands if cmd[1] == "-m"] == ["venv", "pip", "playwright"]
    assert [cmd[1] for cmd in commands if cmd[0] == "npm.cmd"] == ["ci", "run"]
    python.parent.mkdir(parents=True)
    python.touch()
    (tmp_path / "frontend/dist").mkdir(parents=True)
    (tmp_path / "frontend/dist/index.html").touch()
    commands.clear()
    launch_windows.prepare(tmp_path)
    assert len(commands) == 1 and commands[0][2] == "-c"


def test_setup_and_scoped_operations(dashboard):
    checks = dashboard.get("/api/readiness").json()["checks"]
    assert any(c["ready"] and c["name"] == "Workspace" for c in checks)
    workspace = server.DEFAULT_WORKSPACE
    (workspace / "notes.txt").write_text("sample")
    for kind, args in (("list_directory", {"path": "."}), ("search_files", {"path": ".", "query": "notes"}),
                       ("read_file_contents", {"path": "notes.txt"})):
        report = routines.run(("Routine", kind, args), workspace, [])
        assert report["status"] == "completed", report
    for kind, args in (("copy_file", {"source_path": "notes.txt", "destination_path": "copy.txt"}),
                       ("write_file", {"path": "more.txt", "content": "new"})):
        report = routines.run(("Routine", kind, args), workspace, [])
        assert report["status"] == "approval_required", report
    assert routines.run(("Routine", "read_file_contents", {"path": "../outside.txt"}), workspace, [])["status"] == "denied"


def test_expired_pause_and_capacity(dashboard):
    with dashboard.websocket_connect("/ws/agent", headers=HEADERS) as ws:
        ws.send_json({"type": "run_goal", "goal": "Create folder Pending", "planner": "heuristic"})
        decide(ws, until(ws, "approval_required"), "pause")
        paused = until(ws, "approval_required")
        sid = paused["session_id"]
        server._pending_approvals[sid]["expires"] = 0
        server._expire_reviews()
        decide(ws, paused, "resume")
        until(ws, "error")
        assert not (server.DEFAULT_WORKSPACE / "Pending").exists()
        server._active_sessions.update(str(index) for index in range(server._MAX_TASKS))
        ws.send_json({"type": "run_goal", "goal": "Create folder Pending"})
        assert "running" in until(ws, "error")["message"]


def test_routine_only_uses_new_document_and_current_permissions(dashboard, monkeypatch):
    workspace = server.DEFAULT_WORKSPACE
    store = server._memory.routines
    sid = server._memory.create_session()
    entry = {"verification": {"passed": True}, "answer": "private summary",
             "plan": {"arguments": {"path": "old.txt"}}}
    server._memory.record_step(sid, "Summarize old.txt", "read_file_contents", "success", "done", entry)
    server._memory.record_step(sid, "Unverified", "copy_file", "success", "failed", {"verification": {"passed": False}})
    server._memory.record_step(sid, "Command", "run_command", "success", "ok", entry)
    source, = store.available(sid)
    assert source["title"] == "Summarize a document"
    with pytest.raises(ValueError):
        store.save(sid, source["source"], "sk-" + "a" * 26)
    store.save(sid, source["source"], "Read report")
    saved, = store.list()
    assert "private summary" not in str(saved) and "old.txt" not in str(saved)
    doc = workspace.parent / "approved"
    doc.mkdir()
    path = doc / "Radixweb_AI_ML_Coding_Interview_Prep.txt"
    path.write_text("fresh content")
    prompts = []
    monkeypatch.setattr("autopilot_ai.conversation.generate", lambda prompt, *a: prompts.append(prompt) or "new summary")
    recipe = store.prepare({"id": saved["id"], "inputs": {"path": str(path)}})
    assert routines.run(recipe, workspace, [])["status"] == "denied"
    assert not prompts
    assert routines.run(recipe, workspace, [doc])["answer"] == "new summary"
    assert len(prompts) == 1 and "fresh content" in prompts[0] and "private summary" not in prompts[0]


def test_product_routine_new_topic_budget_and_no_export(dashboard, monkeypatch):
    memory = server._memory
    sid = memory.create_session()
    memory.record_step(sid, "Open Amazon, find laptops under INR 50000", "search_web", "success", "ok",
                       {"verification": {"passed": True}})
    source, = memory.routines.available(sid)
    memory.routines.save(sid, source["source"], "Compare prices")
    item, = memory.routines.list()
    inputs = {"topic": "headphones", "budget": "2500"}
    for invalid in ({**inputs, "approved": True}, {**inputs, "budget": "-5"}, {**inputs, "topic": "password=hidden"}):
        with pytest.raises(ValueError):
            memory.routines.prepare({"id": item["id"], "inputs": invalid})
    monkeypatch.setattr("autopilot_ai.tools.search_web", lambda q, n: {
        "query": q, "provider": "DDGS multi-provider metasearch", "count": 0, "results": []})
    recipe = memory.routines.prepare({"id": item["id"], "inputs": inputs})
    report = routines.run(recipe, server.DEFAULT_WORKSPACE, [])
    assert report["plan"]["arguments"]["query"] == "site:amazon.in headphones under INR 2500"
    assert not list(server.DEFAULT_WORKSPACE.iterdir())


def test_office_routines_recheck_permissions(dashboard, monkeypatch, tmp_path):
    from autopilot_ai.connectors import manager

    disabled = manager.Manager(tmp_path / "isolated-mcp")
    monkeypatch.setattr(manager, "manager", disabled)
    for app, extension in (("word", "docx"), ("excel", "xlsx"), ("powerpoint", "pptx")):
        name = f"mcp_{app}_write"
        prepared = ("New document", name, {"path": f"report.{extension}", "content": "sample"})
        report = routines.run(prepared, server.DEFAULT_WORKSPACE, [])
        assert report["status"] == "denied" and report["connection"] == "office"
    assert not list(server.DEFAULT_WORKSPACE.iterdir())


def test_stop_between_approved_steps_does_not_repeat_or_undo_the_first(tmp_path, monkeypatch):
    from autopilot_ai.agent import execute_steps, tool_step
    from autopilot_ai.policy import PathPolicy
    from autopilot_ai.tools import ToolRegistry

    policy = PathPolicy(tmp_path, [])
    registry = ToolRegistry(policy)
    control = task_control.Control()
    execute = registry.execute

    def stop_after_one(*args, **kwargs):
        result = execute(*args, **kwargs)
        control.stop.set()
        return result

    monkeypatch.setattr(registry, "execute", stop_after_one)
    token = task_control.current.set(control)
    try:
        with pytest.raises(task_control.Stopped):
            execute_steps("Two folders", policy, registry, [
                tool_step("create_directory", {"path": name}) for name in ("first", "second")
            ], "heuristic", approved=True)
    finally:
        task_control.current.reset(token)
    assert (tmp_path / "first").is_dir() and not (tmp_path / "second").exists()
    assert len(control.verified) == 1 and control.verified[0]["verification"]["passed"]
