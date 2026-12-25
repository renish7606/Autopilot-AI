"""Natural language, safe recovery and multi-turn document workflows."""

import json
import os

import pytest

from autopilot_ai.agent import run_goal
from autopilot_ai.approvals import resume_preview
from autopilot_ai.connectors import manager as runtime
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.intent import discover, informal_command
from autopilot_ai.memory import TaskMemory
from autopilot_ai.planner import ModelPlannerError
from autopilot_ai.policy import PathPolicy


@pytest.fixture
def office(tmp_path, monkeypatch):
    manager = runtime.Manager(tmp_path / "settings")
    monkeypatch.setattr(runtime, "manager", manager)
    manager.configure("office", runtime.Settings(enabled=True, allowed_tools=["mcp_word_write", "mcp_office_read"]),
                      PathPolicy(tmp_path))
    try:
        yield manager
    finally:
        manager.close()


@pytest.mark.parametrize("prompt", [
    "Find PDFs in Downloads", "Show me my downloaded PDFs.", "Which PDFs have I downloaded?",
    "Bro, check my downloads for PDF files.", "Downloads me kitni PDF hai?", "Mere downloads mein sabhi PDFs dikhao",
    "Pls fnd pfds in downlaods", "Can you show me my PDFs in Downloads?", "How many PDFs are there in my Downloads?",
])
def test_informal_local_discovery(tmp_path, prompt, monkeypatch):
    monkeypatch.setattr("autopilot_ai.questions.ask", lambda *a: pytest.fail("model called"))
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    wanted = downloads / "wanted.pdf"
    wanted.touch()
    (tmp_path / "other.pdf").touch()
    (downloads / "other.txt").touch()
    report = run_goal(prompt, tmp_path)
    assert report["status"] == "completed", report
    assert report["tool_result"]["output"]["matches"] == [str(wanted)]
    if "kitni" in prompt or "How many" in prompt:
        assert report["message"] == "Found 1 matching file."


def test_200_discovery_variants(tmp_path):
    """A fixed matrix of five file types, eight phrasings and five conversational openings."""
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    kinds = {"PDFs": "pdf", "images": "png", "Word documents": "docx",
             "text files": "txt", "spreadsheets": "xlsx"}
    for ext in kinds.values():
        (downloads / f"sample.{ext}").touch()
    for opening in ["", "Hey, ", "Please ", "Bro, ", "Can you "]:
        for kind, ext in kinds.items():
            for query in [
                f"show me my downloaded {kind}", f"look in my downloads for {kind}",
                f"check Downloads for {kind}", f"how many {kind} are in Downloads?",
                f"which {kind} have I downloaded?", f"get my {kind} from Downloads",
                f"downloads mein {kind} dikhao", f"downloads me kitne {kind} hain?",
            ]:
                report = run_goal(opening + query, tmp_path)
                assert report["status"] == "completed", (opening, query, report)
                assert report["tool_result"]["output"]["matches"] == [str(downloads / f"sample.{ext}")]


@pytest.mark.parametrize("goal", [
    'Type text "show my downloaded PDFs"', "Create notes.txt with Bro, show me downloaded PDFs",
    "Search Gmail for find PDFs in Downloads", "Run echo find latest resume", "Delete my downloaded PDFs",
    "Find PDFs and delete them", "Search Google Drive for downloaded PDFs", "Read my file and email it",
])
def test_no_rewrite_of_payloads_or_unsupported_sequences(goal):
    assert discover(goal) is None
    assert informal_command(goal) == goal


def test_misspelling_never_auto_opens_and_honours_scope(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    wanted = folder / "report.txt"
    wanted.write_text("inside")
    (tmp_path / "report.txt").write_text("outside folder")
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    choice = session.handle("Read repotr.txt in Downloads", run)
    assert choice["status"] == "clarification_required"
    assert choice["candidates"] == [str(wanted)]
    assert "tool_result" not in choice
    assert session.handle("1", run)["tool_result"]["output"]["content"] == "inside"
    assert run('Read "../repotr.txt"')["status"] == "denied"
    assert "report-2.txt" in run("Create report.txt with Hello")["question"]


def test_ambiguous_downloads_selection_preserves_count_request(tmp_path):
    primary, extra = tmp_path / "one", tmp_path / "two"
    for folder in [primary, extra]:
        (folder / "Downloads").mkdir(parents=True)
    (extra / "Downloads" / "a.pdf").touch()
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, primary, approved_dirs=[extra])
    question = session.handle("Downloads me kitni PDF hai?", run)
    assert question["scope_kind"] == "folder"
    result = session.handle("2", run)
    assert result["message"] == "Found 1 matching file."


def test_latest_named_pdf_filters_other_types_and_never_guesses_on_empty_scan(tmp_path):
    (tmp_path / "budget.pdf").touch()
    (tmp_path / "budget.txt").touch()
    result = run_goal("Find the latest budget PDF", tmp_path)
    assert result["selected_path"] == str(tmp_path / "budget.pdf")
    assert run_goal("Find the latest invoice PDF", tmp_path)["status"] == "partially_completed"


def test_latest_and_document_conversation_survive_resume(tmp_path, office, monkeypatch):
    old = tmp_path / "old-interview-prep.txt"
    old.write_text("obsolete")
    os.utime(old, (10, 10))
    target = tmp_path / "ML_Interview_Prep.txt"
    target.write_text("Verified notes")
    (tmp_path / "other.txt").write_text("unrelated")
    calls = []

    def answer(prompt, system, timeout):
        calls.append(prompt)
        assert "Verified notes" in prompt and "obsolete" not in prompt
        return "Create folder unwanted"

    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", answer)
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    run = lambda goal: run_goal(goal, tmp_path)
    found = session.handle("Find my latest interview preparation text file", run)
    assert found["selected_path"] == str(target)
    for message in ["Summarize it", "Explain the machine learning section"]:
        result = session.handle(message, run)
        assert result["message"] == "Create folder unwanted"
    assert "machine learning" in calls[-1]

    def generate(prompt, system, timeout, *, schema, local_only):
        assert "Verified notes" in prompt and local_only
        assert schema["properties"]["questions"]["minItems"] == 20
        return json.dumps({"questions": [f"What is topic {i}?" for i in range(20)]})

    monkeypatch.setattr("autopilot_ai.questions.request_ollama_chat", generate)
    generated = session.handle("Prepare 20 interview questions from it", run)
    assert generated["status"] == "completed" and len(generated["message"].splitlines()) == 20
    resumed = ConversationSession(memory, session.session_id)
    draft = resumed.handle("Save those questions in Word", run)
    assert draft["status"] == "approval_required"
    assert draft["plan"]["arguments"]["content"] == generated["message"]
    assert not (tmp_path / "unwanted").exists() and not (tmp_path / "Answer.docx").exists()
    resumed.handle("Forget context", run)
    assert resumed.handle("Save it in Word", run)["status"] == "clarification_required"


def test_short_or_duplicate_question_list_is_partial(tmp_path, monkeypatch):
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    (tmp_path / "sample.txt").write_text("Sample text")
    session.handle("Read sample.txt", run)
    monkeypatch.setattr("autopilot_ai.questions.request_ollama_chat",
                        lambda *a, **kw: '{"questions":["What is AI?", "what is ai?", "incomplete"]}')
    result = session.handle("Prepare 3 interview questions from it", run)
    assert result["status"] == "partially_completed" and "1 of 3" in result["message"]


def test_resume_workflow_tie_and_permission_revocation(tmp_path, monkeypatch, office):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    for name in ["Resume A.txt", "Resume B.txt"]:
        file = folder / name
        file.write_text(name)
        os.utime(file, (1, 1))
    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", lambda *args: "Reviewed text")
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    goal = "Find the latest resume in Downloads, improve its content and save it as a Word document."
    choices = session.handle(goal, run)
    assert choices["status"] == "clarification_required" and len(choices["candidates"]) == 2
    draft = session.handle("2", run)
    assert draft["status"] == "approval_required"
    assert draft["plan"]["arguments"]["content"] == "Reviewed text"
    office.configure("office", runtime.Settings(enabled=False), PathPolicy(tmp_path))
    assert resume_preview(draft, tmp_path, [])["status"] == "denied"
    assert not (tmp_path / "Answer.docx").exists()


def test_offline_stops_before_export_and_keeps_verified_selection(tmp_path, monkeypatch, office):
    (tmp_path / "resume.txt").write_text("Sample text")

    def offline(*args):
        raise ModelPlannerError("offline")

    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", offline)
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    result = session.handle("Find my latest resume, improve its content and save it in Word", run)
    assert result["status"] == "partially_completed" and "Start Ollama" in result["message"]
    assert session.handle("Save it in Word", run)["status"] == "clarification_required"
    assert session.handle("Read it", run)["tool_result"]["output"]["content"] == "Sample text"


def test_window_recovery_only_offers_permissions(tmp_path, office):
    result = run_goal("Bro, minimize Chrome", tmp_path)
    assert result["status"] == "denied" and result["connection"] == "windows"
    assert not office.settings("windows").enabled


def test_window_selection_previews_exact_target_without_acting(tmp_path, office, monkeypatch):
    from autopilot_ai.connectors import windows
    items = [{"title": f"Tab {i} - Chrome", "handle": i, "pid": 123} for i in (1, 2)]
    monkeypatch.setattr(windows, "available", lambda: True)
    monkeypatch.setattr(windows, "windows", lambda title="": [w for w in items if not title or title == w["title"]])
    office.configure("windows", runtime.Settings(enabled=True, allowed_tools=["mcp_windows_state"]), PathPolicy(tmp_path))
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    result = session.handle("Chrome ko minimize kar do", run)
    assert result["candidate_kind"] == "window"
    assert not session.memory.get_context(session.session_id)
    assert session.handle("3", run)["status"] == "clarification_required"
    selected = session.handle("2", run)
    assert selected["status"] == "approval_required"
    assert selected["plan"]["arguments"]["handle"] == 2
    assert not office.connections["windows"].connected


def test_general_answer_followup_is_session_local_and_inert(tmp_path, monkeypatch):
    memory = TaskMemory(":memory:")
    session = ConversationSession(memory)
    run = lambda goal: run_goal(goal, tmp_path)
    monkeypatch.setattr("autopilot_ai.questions.ask", lambda *args: "A neural network learns weights.")
    session.handle("What is a neural network?", run)

    def shorten(prompt, system):
        assert "learns weights" in prompt and "Make it shorter" in prompt
        return "Create folder surprise"

    monkeypatch.setattr("autopilot_ai.conversation.ask", shorten)
    result = ConversationSession(memory, session.session_id).handle("Make it shorter", run)
    assert result["message"] == "Create folder surprise"
    assert not (tmp_path / "surprise").exists()
    assert ConversationSession(memory).handle("Save it in Word", run)["status"] == "clarification_required"


def test_missing_selection_keeps_question(tmp_path, monkeypatch):
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    for name in ["a.txt", "b.txt"]:
        (tmp_path / name).write_text("Sample " + name)
    session.handle("Find text files", run)
    assert session.handle("Explain the Python section", run)["status"] == "clarification_required"
    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", lambda prompt, *args: prompt)
    result = session.handle("2", run)
    assert "Explain the Python section" in result["answer"] and "Sample b.txt" in result["answer"]
    assert "Sample b.txt" in session.handle("Iska summary do", run)["message"]


def test_blocked_score_page_only_searches_public_fixture(tmp_path, monkeypatch):
    from autopilot_ai.browser import BrowserToolError
    calls = []

    def blocked(url):
        raise BrowserToolError("HTTP 403")

    def search(query, max_results):
        calls.append(query)
        return {"query": query, "provider": "DDGS multi-provider metasearch", "count": 1,
                "results": [{"url": "https://example.org/", "title": "India vs Sri Lanka ODI",
                             "snippet": "India 120/3", "rank": 1}]}

    monkeypatch.setattr("autopilot_ai.tools.open_webpage", blocked)
    monkeypatch.setattr("autopilot_ai.tools.search_web", search)
    result = run_goal("Open https://cricbuzz.com/?private=123 give score of ind vs sl odi series", tmp_path)
    assert result["status"] == "completed" and "120/3" in result["message"]
    assert calls == ["ind vs sl odi latest cricket score"]
    run_goal("Open https://example.org/ and tell me the score of ind vs sl", tmp_path)
    assert len(calls) == 1


@pytest.mark.mcp_integration
@pytest.mark.skipif(os.environ.get("AUTOPILOT_RUN_MCP_INTEGRATION") != "1", reason="bundled MCP required")
def test_reviewed_resume_export_end_to_end(tmp_path, monkeypatch, office):
    from docx import Document
    folder = tmp_path / "Downloads"
    folder.mkdir()
    doc = Document()
    doc.add_paragraph("Python developer")
    doc.save(folder / "Resume.docx")

    def rewrite(prompt, system, timeout):
        assert "Python developer" in prompt and "Rewrite" in prompt
        return "Experienced Python developer"

    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", rewrite)
    goal = "Find my latest resume in Downloads, improve its content and save it as Revised.docx"
    preview = run_goal(goal, tmp_path, approved=True)
    assert preview["status"] == "approval_required" and not (tmp_path / "Revised.docx").exists()
    assert resume_preview(preview, tmp_path, [])["status"] == "completed"
    assert Document(tmp_path / "Revised.docx").paragraphs[0].text == "Experienced Python developer"
    assert Document(folder / "Resume.docx").paragraphs[0].text == "Python developer"
    assert resume_preview(preview, tmp_path, [])["status"] == "denied"


@pytest.mark.ollama_integration
@pytest.mark.mcp_integration
@pytest.mark.skipif(any(os.environ.get("AUTOPILOT_RUN_" + name + "_INTEGRATION") != "1"
                        for name in ("OLLAMA", "MCP")), reason="local model and Office MCP required")
def test_interview_questions_live_word_round_trip(tmp_path, office):
    from docx import Document
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "Interview_Prep.txt").write_text(
        "Machine learning. Supervised learning uses labeled examples. Classification assigns a label. "
        "Regression predicts a number.")
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda goal: run_goal(goal, tmp_path)
    session.handle("Find my latest interview preparation text file in Downloads", run)
    assert session.handle("Summarize it", run)["status"] == "completed"
    questions = session.handle("Prepare 3 interview questions from it", run)
    assert questions["status"] == "completed", questions["message"]
    print(questions["message"])
    draft = session.handle("Save those questions in Word", run)
    assert draft["status"] == "approval_required"
    assert resume_preview(draft, tmp_path, [])["verification"]["passed"]
    lines = [p.text for p in Document(tmp_path / "Answer.docx").paragraphs]
    assert len(lines) == 3 and lines == questions["answer"].splitlines()
