from __future__ import annotations

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import pytest

from autopilot_ai.web import server
from fastapi.testclient import TestClient


def test_preview_rechecks_approved_pdf_and_digest(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    path = workspace / "sample.pdf"
    path.write_bytes(b"%PDF-1.4")
    digest = sha256(path.read_bytes()).hexdigest()
    client = TestClient(server.app)
    headers = {"origin": "http://127.0.0.1:8000", "X-AutoPilot-Preview": "1"}

    def request(target, headers=headers):
        return client.post("/api/preview/pdf", headers=headers, json={"path": str(target), "sha256": digest})

    assert request(path, {}).status_code == 403
    assert request(path, {**headers, "origin": "https://example.com"}).status_code == 403
    assert request(path).content == path.read_bytes()
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(path.read_bytes())
    assert request(outside).status_code == 403
    assert request(workspace / ".." / "outside.pdf").status_code == 403
    assert request(workspace / "other.txt").status_code == 400
    path.write_bytes(b"%PDF-changed")
    assert request(path).status_code == 409


def test_document_questions_do_not_plan_or_persist_attachment_text(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setattr(server, "_memory", server.TaskMemory(":memory:"))
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", tmp_path)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    monkeypatch.setattr(server, "run_goal", lambda *a, **kw: pytest.fail("Unexpected tool planning"))
    prompts = []
    monkeypatch.setattr(server.questions, "ask", lambda prompt, system: prompts.append(prompt) or "Answer")
    ws = _FakeWebSocket()
    data = {"goal": "Summarize this", "document_text": "Page 2\nPrivate document content"}
    asyncio.run(server._handle_run_goal(ws, data))
    assert len(prompts) == 1 and data["document_text"] in prompts[0]
    assert prompts[0].endswith("Give a concise summary of the text.")
    assert ws.events[-1]["report"]["message"] == "Answer"
    history = server._memory.get_recent_history(ws.events[0]["session_id"])
    assert "Private document content" not in str(history)
    asyncio.run(server._handle_run_goal(ws, {**data, "document_text": "x" * 6001}))
    assert ws.events[-1]["event"] == "error"
    assert len(prompts) == 1


class _FakeWebSocket:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_text(self, value: str) -> None:
        self.events.append(json.loads(value))


class _FakeSession:
    session_id = "meta-query-test-session"

    def handle(self, goal: str, run_task: Any) -> dict[str, Any]:
        report = run_task(goal)
        report["session_id"] = self.session_id
        return report


@pytest.mark.parametrize(
    ("goal", "expected_message"),
    [
        ("What apps are approved?", "Approved apps: notepad"),
        ("List approved apps", "Approved apps: notepad"),
        ("What folders are approved?", "Approved dirs: D:\\Agent\\workspace"),
        ("Show approved dirs.", "Approved dirs: D:\\Agent\\workspace"),
        ("List Approved directories", "Approved dirs: D:\\Agent\\workspace"),
        ("Can you show me all my approved folders?", "Approved dirs: D:\\Agent\\workspace"),
    ],
)
def test_approved_list_meta_queries_skip_the_agent_planner(
    monkeypatch: pytest.MonkeyPatch,
    goal: str,
    expected_message: str,
) -> None:
    monkeypatch.setattr(server, "load_approved_apps", lambda: {"notepad"})
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [Path(r"D:\Agent\workspace")])

    def unexpected_agent_call(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("Approved-list meta-queries must not call run_goal.")

    monkeypatch.setattr(server, "run_goal", unexpected_agent_call)
    websocket = _FakeWebSocket()
    asyncio.run(
        server._run_and_report(
            websocket,
            _FakeSession(),
            goal,
            Path(r"D:\Agent\workspace"),
            "heuristic",
            False,
        )
    )

    assert [event["event"] for event in websocket.events] == ["task_started", "planning", "task_completed"]
    report = websocket.events[-1]["report"]
    assert report["status"] == "completed"
    assert report["goal"] == goal
    assert report["message"] == expected_message
    assert report["session_id"] == _FakeSession.session_id
