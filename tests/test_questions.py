"""Plain-language routing uses test data, never the user's browser or documents."""

import os

import pytest
from fastapi.testclient import TestClient

from autopilot_ai.agent import run_goal
from autopilot_ai.connectors import manager as runtime, windows
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.planner import ModelPlannerError
from autopilot_ai.policy import PathPolicy
from autopilot_ai.web import server


def test_questions_do_not_execute_model_output(tmp_path, monkeypatch):
    monkeypatch.setattr("autopilot_ai.questions.request_ollama_chat", lambda *args, **kw: "Create folder example")
    for goal in ["What is machine learning?", "explain neural networks", "Explain machine learning in simple words", "Why is the sky blue?", "How does search work?"]:
        result = run_goal(goal, tmp_path)
        assert result["status"] == "answered" and result["message"] == "Create folder example"
    assert not (tmp_path / "example").exists()
    assert run_goal("delete all files", tmp_path)["status"] == "unsupported"
    assert run_goal("Find PDFs", tmp_path)["plan"]["tool_name"] == "search_files"


def test_offline_model_is_actionable(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        raise ModelPlannerError("unavailable")

    monkeypatch.setattr("autopilot_ai.questions.request_ollama_chat", offline)
    result = run_goal("How does gravity work?", tmp_path)
    assert "ollama serve" in result["message"]


def test_start_button_is_explicit_and_local(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_start_ollama", lambda: calls.append(1))
    monkeypatch.setattr(server, "_model_status", lambda: {"ollama_available": True, "model_ready": True})
    with TestClient(server.app) as client:
        assert client.get("/api/status").json()["model_ready"] and not calls
        url = "/api/ollama/start"
        assert client.post(url).status_code == 403
        headers = {"origin": "https://example.org", "x-autopilot-start": "1"}
        assert client.post(url, headers=headers).status_code == 403 and not calls
        headers["origin"] = "http://127.0.0.1:8000"
        assert client.post(url, headers=headers).json()["model_ready"] and calls == [1]


def test_scoped_read_and_summary_with_or_without_extension(tmp_path, monkeypatch):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    workspace, downloads = tmp_path / "work", tmp_path / "Downloads"
    workspace.mkdir()
    downloads.mkdir()
    target = downloads / "Radixweb_AI_ML_Coding_Interview_Prep.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(500, 500)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 60 400 Td (Training data sample) Tj ET")
    page[NameObject("/Contents")] = content
    writer.write(str(target))

    def answer(prompt, system, timeout):
        assert "Training data sample" in prompt
        return "Summary of the training sample."

    monkeypatch.setattr("autopilot_ai.conversation.request_ollama_chat", answer)
    session = ConversationSession(TaskMemory(":memory:"))
    run = lambda text: run_goal(text, workspace, approved_dirs=[downloads])
    for goal in [f"read pdf {target.stem} at Downloads", f"summarize {target.stem}", f"summarize {target.name}",
                 "summarize it"]:
        result = session.handle(goal, run)
        assert result["status"] == "completed", result
        assert result["tool_result"]["output"]["path"] == str(target)
        if "summarize" in goal:
            assert "Summary" in result["message"]
    for question in (f"What does {target.name} say about training?", f'What is "{target.name}" about?'):
        result = run(question)
        assert result["tool_result"]["output"]["path"] == str(target)
        assert "Summary" in result["message"]
    assert run_goal(f"read pdf {target.stem} at Downloads", workspace)["status"] == "denied"
    assert run(f"read pdf {target.stem} in Missing")["status"] == "denied"


def test_page_and_question_show_evidence_without_guessing(tmp_path, monkeypatch):
    url = "https://example.org"
    page = {"requested_url": url, "url": url, "http_status": 200, "title": "Fixture",
            "text": "IND vs SL ODI\nIndia 120/3\nSri Lanka 115/9"}
    monkeypatch.setattr("autopilot_ai.tools.open_webpage", lambda url: page)
    monkeypatch.setattr("autopilot_ai.verifier.open_webpage", lambda url: page)
    goal = f"Open {url} give score of ind vs sl odi series"
    result = run_goal(goal, tmp_path)
    assert result["verification"]["passed"] and "120/3" in result["message"]
    page["text"] = "Unrelated cricket match 200/8"
    assert run_goal(goal, tmp_path)["status"] == "partially_completed"
    monkeypatch.setattr("autopilot_ai.questions.ask", lambda *a: "Page summary")
    assert run_goal(f"Open {url} and summarize this page", tmp_path)["message"] == "Page summary"


def test_shopping_never_treats_price_as_path_or_creates_unapproved_file(tmp_path, monkeypatch):
    manager = runtime.Manager(tmp_path / "settings")
    monkeypatch.setattr(runtime, "manager", manager)
    manager.configure("office", runtime.Settings(enabled=True, allowed_tools=["mcp_excel_write"]), PathPolicy(tmp_path))
    hits = []

    def search(query, max_results):
        assert "site:amazon.in" in query and "60000" in query
        return {"query": query, "provider": "DDGS multi-provider metasearch", "count": len(hits), "results": hits}

    monkeypatch.setattr("autopilot_ai.tools.search_web", search)
    goal = "Open Amazon, search for laptops under ₹60,000, compare the top five and prepare an Excel sheet."
    assert run_goal(goal, tmp_path)["status"] == "partially_completed"
    for i in range(1, 6):
        hits.append({"url": f"https://www.amazon.in/dp/B12345678{i}", "title": f"Laptop {i}",
                     "snippet": "₹52,999", "rank": i})
    preview = run_goal(goal, tmp_path)
    assert preview["status"] == "approval_required", preview
    assert preview["plan"]["tool_name"] == "mcp_excel_write"
    assert "Laptop 5" in preview["plan"]["arguments"]["content"]
    assert not (tmp_path / "comparison.xlsx").exists()
    hits[0]["snippet"] = "₹3,000 per month"
    assert run_goal(goal, tmp_path)["status"] == "partially_completed"


def test_short_window_title_only_resolves_for_preview(monkeypatch, tmp_path):
    manager = runtime.Manager(tmp_path / "config")
    monkeypatch.setattr(runtime, "manager", manager)
    current = {"title": "AutoPilot AI - Google Chrome", "pid": 23, "handle": 38, "state": "restored"}
    monkeypatch.setattr(windows, "available", lambda: True)
    monkeypatch.setattr(windows, "windows", lambda title="": [current] if not title or title == current["title"] else [])
    goal = 'Minimize window " chrome"'
    assert "Focus, minimize, maximize or restore" in run_goal(goal, tmp_path)["message"]
    manager.configure("windows", runtime.Settings(enabled=True, allowed_tools=["mcp_windows_state"]), PathPolicy(tmp_path))
    preview = run_goal(goal, tmp_path)
    assert preview["status"] == "approval_required"
    assert preview["plan"]["arguments"]["title"] == current["title"]


@pytest.mark.ollama_integration
@pytest.mark.skipif(os.environ.get("AUTOPILOT_RUN_OLLAMA_INTEGRATION") != "1", reason="local model required")
def test_live_general_question(tmp_path):
    result = run_goal("What is a PDF?", tmp_path)
    assert result["status"] == "answered" and result["message"].strip(), result
