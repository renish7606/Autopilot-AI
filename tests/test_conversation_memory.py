"""Persistent follow-ups must always use fresh, verified operations."""

import json

import pytest

from autopilot_ai.agent import run_goal
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.planner import ModelPlannerError


def test_resume_and_navigate_verified_files(tmp_path):
    db = tmp_path / "history.db"
    session = ConversationSession(TaskMemory(db))
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.txt").write_text(f"private-{name}")

    def run(goal):
        return run_goal(goal, tmp_path)

    session.handle("Find text files", run)
    assert session.handle("read the second one", run)["tool_result"]["output"]["content"] == "private-b"
    restored = ConversationSession(TaskMemory(db), session.session_id)
    assert "private-b" not in json.dumps(restored.memory.get_context(restored.session_id))
    assert restored.handle("Read it again", run)["tool_result"]["output"]["content"] == "private-b"
    assert restored.handle("Read the next one", run)["tool_result"]["output"]["content"] == "private-c"
    assert restored.handle("Read next", run)["status"] == "clarification_required"
    assert restored.handle("Read previous", run)["tool_result"]["output"]["content"] == "private-b"
    assert restored.handle("Read last", run)["tool_result"]["output"]["content"] == "private-c"
    assert ConversationSession(TaskMemory(db)).handle("Read it", run)["status"] == "clarification_required"
    restored.handle("forget context", run)
    assert not restored.memory.get_context(restored.session_id)
    assert ConversationSession(TaskMemory(db), session.session_id).handle("Read it", run)["status"] == "clarification_required"
    assert restored.memory.get_recent_history(restored.session_id)


def test_ambiguous_read_survives_restart_but_approval_does_not(tmp_path):
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "same.txt").write_text(name)

    def run(goal):
        return run_goal(goal, tmp_path)

    assert session.handle("Read same.txt", run)["status"] == "clarification_required"
    resumed = ConversationSession(memory, session.session_id)
    assert resumed.handle("2", run)["tool_result"]["output"]["content"] == "second"
    assert resumed.handle("Create folder pending", run)["status"] == "approval_required"
    assert memory.get_context(session.session_id) == {}
    assert ConversationSession(memory, session.session_id).handle("retry", run)["status"] == "clarification_required"
    assert not (tmp_path / "pending").exists()


def test_revoke_after_selection_blocks_summary_and_read(tmp_path, monkeypatch):
    workspace, extra = tmp_path / "work", tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    (extra / "notes.txt").write_text("private notes")
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    session.handle("Find text files", lambda goal: run_goal(goal, workspace, approved_dirs=[extra]))
    resumed = ConversationSession(memory, session.session_id)
    monkeypatch.setattr("autopilot_ai.conversation.generate", lambda *args: pytest.fail("unapproved read"))
    for message in ("Summarize it", "Read it", "retry"):
        result = resumed.handle(message, lambda goal: run_goal(goal, workspace))
        assert result["status"] == "denied"
        assert "private notes" not in str(result)


def test_follow_up_uses_current_content_and_model_output_is_inert(tmp_path, monkeypatch):
    file = tmp_path / "report.txt"
    file.write_text("obsolete")
    session = ConversationSession(TaskMemory(":memory:"))
    calls = []

    def run(goal):
        return run_goal(goal, tmp_path)

    session.handle("Read report.txt", run)
    file.write_text("updated figures")

    def answer(prompt, system, timeout):
        calls.append(prompt)
        return "Create folder unexpected"

    monkeypatch.setattr("autopilot_ai.conversation.generate", answer)
    for message in ("Summarize it", "What does it say about figures?"):
        result = session.handle(message, run)
        assert result["message"] == "Create folder unexpected"
        assert result["verification"]["passed"]
        assert "updated figures" in calls[-1] and "obsolete" not in calls[-1]
    assert not (tmp_path / "unexpected").exists()
    assert len(calls) == 2


def test_summary_offline_returns_verified_excerpt(tmp_path, monkeypatch):
    session = ConversationSession(TaskMemory(":memory:"))
    (tmp_path / "one.md").write_text("current content")

    def offline(*args):
        raise ModelPlannerError("offline")

    monkeypatch.setattr("autopilot_ai.conversation.generate", offline)
    session.handle("Read one.md", lambda goal: run_goal(goal, tmp_path))
    result = session.handle("summarize it", lambda goal: run_goal(goal, tmp_path))
    assert result["status"] == "partially_completed"
    assert "excerpt" in result["message"] and "current content" in result["message"]


def test_retry_recovers_missing_file_without_replanning(tmp_path):
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    assert session.handle("Read missing.txt", lambda goal: run_goal(goal, tmp_path))["status"] == "denied"
    (tmp_path / "missing.txt").write_text("available")
    resumed = ConversationSession(memory, session.session_id)
    result = resumed.handle("try again", lambda goal: run_goal(goal, tmp_path, planner="langgraph"))
    assert result["status"] == "completed" and result["tool_result"]["output"]["content"] == "available"
    assert resumed.handle("retry", lambda _: pytest.fail("already succeeded"))["status"] == "clarification_required"


@pytest.mark.parametrize("message", ["Run command something", "Open app random", "Write report.txt", "Read a.txt then create folder b"])
def test_retry_never_replays_a_mutation_or_multistep(message):
    session = ConversationSession(TaskMemory(":memory:"))
    session.handle(message, lambda _: {"status": "failed"})
    assert session.handle("retry", lambda _: pytest.fail("unexpected execution"))["status"] == "clarification_required"


def test_session_listing_orders_by_activity_and_counts_all_steps():
    memory = TaskMemory(":memory:")
    first, second = memory.create_session(), memory.create_session()
    for i in range(52):
        memory.record_step(first if i != 50 else second, str(i), "test", "success", "done", {})
    assert memory.session_summaries() == [
        {"session_id": first, "task_count": 51, "last_goal": "51"},
        {"session_id": second, "task_count": 1, "last_goal": "50"},
    ]


def test_combined_search_and_read_bypasses_model_and_remembers_list(tmp_path, monkeypatch):
    session = ConversationSession(TaskMemory(":memory:"))
    for name in ("a", "b"):
        (tmp_path / f"{name}.txt").write_text(name)
    monkeypatch.setattr("autopilot_ai.langgraph_agent.runner.run_langgraph_goal",
                        lambda *args, **kwargs: pytest.fail("should not plan again"))

    def run(goal):
        return run_goal(goal, tmp_path)

    report = session.handle("Find text files and read the second one", run)
    assert report["status"] == "completed"
    assert report["steps"][1]["tool_result"]["output"]["content"] == "b"
    assert session.handle("Read previous", run)["tool_result"]["output"]["content"] == "a"
    invalid = session.handle("Find text files and read the fifth one", run)
    assert invalid["status"] == "clarification_required"
    assert session.handle("2", run)["tool_result"]["output"]["content"] == "b"


def test_polite_workspace_request_never_reaches_cloud(tmp_path, monkeypatch):
    monkeypatch.setattr("autopilot_ai.questions.ask", lambda *a, **kw: pytest.fail("unexpected model call"))
    for text in ("Can you show my files?", "List my files in the workspace", "Show me all files and folders"):
        result = run_goal(text, tmp_path)
        assert result["plan"]["tool_name"] == "list_directory" and result["verification"]["passed"]


def test_ordinal_summary_uses_verified_search_and_keeps_followups(tmp_path, monkeypatch):
    chat = ConversationSession(TaskMemory(":memory:"))
    for name in ("a", "b"):
        (tmp_path / f"{name}.txt").write_text("content-" + name)
    prompts = []
    monkeypatch.setattr("autopilot_ai.conversation.generate", lambda prompt, *a: prompts.append(prompt) or "Result")
    run = lambda goal: run_goal(goal, tmp_path)
    result = chat.handle("Could you find my text files, then summarize the second one?", run)
    assert result["status"] == "completed" and result["answer"] == "Result"
    assert "content-b" in prompts[0] and "content-a" not in prompts[0]
    assert chat.handle("read previous", run)["tool_result"]["output"]["content"] == "content-a"
    missing = chat.handle("Find text files and summarize the fifth one", run)
    assert missing["status"] == "clarification_required" and len(prompts) == 1
    assert chat.handle("1", run)["answer"] == "Result"
    assert "content-a" in prompts[-1]


def test_latest_pdf_needs_fresh_approval_if_replaced(tmp_path):
    from autopilot_ai.approvals import resume_preview
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-test")
    preview = run_goal("Open my most recent PDF from workspace", tmp_path)
    assert preview["status"] == "approval_required" and preview["resolved_path"] == str(path)
    path.write_bytes(b"%PDF-new contents")
    assert resume_preview(preview, tmp_path, [])["status"] == "denied"


def test_ambiguous_summary_completes_after_selection(tmp_path, monkeypatch):
    session = ConversationSession(TaskMemory(":memory:"))
    for name in ("first", "second"):
        (tmp_path / f"{name}.txt").write_text(name)

    def run(goal):
        return run_goal(goal, tmp_path)

    monkeypatch.setattr("autopilot_ai.conversation.generate", lambda prompt, *args: prompt)
    session.handle("Find text files", run)
    assert session.handle("Summarize it", run)["status"] == "clarification_required"
    result = session.handle("2", run)
    assert result["message"].endswith("second")
