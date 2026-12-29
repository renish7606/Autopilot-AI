"""Opt-in production dashboard tests on an isolated loopback port."""

import os
from pathlib import Path
import socket
import threading
import time

import pytest


def _sample_pdf(path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject

    writer = PdfWriter()
    for label in ("First page", "Second page"):
        page = writer.add_blank_page(width=400, height=540)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 18 Tf 30 470 Td ({label}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(str(path))


def test_open_pdf_from_verified_edge_title(tmp_path,monkeypatch):
    from autopilot_ai.agent import run_goal
    from autopilot_ai.conversation import ConversationSession
    from autopilot_ai.memory import TaskMemory

    workspace=tmp_path/"workspace"
    workspace.mkdir()
    downloads=tmp_path/"Downloads"
    nested=downloads/"Books"
    nested.mkdir(parents=True)
    pdf=nested/"Atomic habits ( PDFDrive ).pdf"
    _sample_pdf(pdf)
    (workspace/"Atomic Habits notes.pdf").write_bytes(b"Wrong document")
    memory=TaskMemory(":memory:")
    chat=ConversationSession(memory)
    windows={"windows":[{"title":"ChatGPT"},{"title":pdf.name+" and 1 more page - Personal - Microsoft Edge",
                         "state":"minimized"}, {"title":r"..\private.pdf - Edge"}]}
    def listing(verified=True):
        chat.handle("List open windows",lambda goal: {
            "goal":goal,"status":"completed","plan":{"tool_name":"mcp_windows_list"},
            "tool_result":{"status":"success","output":windows},"verification":{"passed":verified}})
    prompts=[]
    monkeypatch.setattr("autopilot_ai.ai.runtime.request_ollama_chat",
                        lambda prompt,*args,**kw:prompts.append(prompt) or "Summary based on sample text")
    monkeypatch.setattr("autopilot_ai.langgraph_agent.runner.run_langgraph_goal",
                        lambda *a,**kw:pytest.fail("Unexpected desktop or model planning"))
    goal="can you summarize that open atomic habit pdf"
    run=lambda text:run_goal(text,workspace,approved_dirs=[downloads])
    listing()
    assert memory.get_context(chat.session_id)["window_pdfs"]==[pdf.name]
    chat=ConversationSession(memory,chat.session_id)
    result=chat.handle(goal,run)
    assert result["status"]=="completed" and result["plan"]["tool_name"]=="read_file_contents"
    assert result["tool_result"]["output"]["path"]==str(pdf)
    assert "First page" in prompts[0] and "Microsoft Edge" not in prompts[0]
    assert chat.handle("Summarize it",run)["answer"]=="Summary based on sample text"
    listing()
    missing=chat.handle(goal,lambda text:run_goal(text,workspace))
    assert missing["status"]=="clarification_required" and "Attach" in missing["question"]
    listing(False)
    choices=chat.handle(goal,run)
    assert choices["status"]=="clarification_required" and len(choices["candidates"])==2
    listing()
    _sample_pdf(workspace/pdf.name)
    choices=chat.handle("Summarize that open PDF",run)
    assert choices["status"]=="clarification_required" and len(choices["candidates"])==2
    assert len(prompts)==2
    selected=chat.handle("1",run)
    assert selected["answer"]=="Summary based on sample text"
    assert selected["tool_result"]["output"]["path"]==choices["candidates"][0]


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("AUTOPILOT_RUN_BROWSER_INTEGRATION") != "1",
                    reason="enable local Chromium tests to exercise the dashboard")
def test_built_dashboard_approvals(tmp_path, monkeypatch):
    import uvicorn
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from playwright.sync_api import sync_playwright
    from autopilot_ai.memory import TaskMemory
    from autopilot_ai.connectors import manager as mcp_runtime
    from autopilot_ai.web import server

    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        pytest.skip("Build the dashboard before running the browser UI test.")
    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(dist.parents[1] / "down" / "playwright-browsers"))
    model = {"ollama_available": False, "model_ready": False, "model": "test-model"}
    monkeypatch.setattr(server, "_model_status", lambda: model.copy())
    monkeypatch.setattr(server, "_start_ollama", lambda: model.update(ollama_available=True, model_ready=True))
    monkeypatch.setattr("autopilot_ai.ai.runtime.request_ollama_chat", lambda *a, **kw: "An example chat answer.")
    monkeypatch.setattr("autopilot_ai.conversation.generate", lambda *a: "Answer about the sample PDF.")
    manager = mcp_runtime.Manager(tmp_path / "mcp-config")
    accounts = {}

    def vault(name, action="read", value=None):
        if action == "save":
            accounts[name] = value
        if action == "delete":
            accounts.pop(name, None)
        return accounts.get(name)

    monkeypatch.setattr(mcp_runtime.cloud_auth, "vault", vault)
    monkeypatch.setattr(server.credentials, "models", lambda *args: ["gemini-test", "gemini-test-two"])
    shared = []
    monkeypatch.setattr(server.providers, "complete",
                        lambda *args: shared.append(args[3]) or "Example cloud answer.")
    monkeypatch.setattr(mcp_runtime, "manager", manager)
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", tmp_path)
    monkeypatch.setattr(server, "_memory", TaskMemory(":memory:"))
    monkeypatch.setattr(server, "_sessions", {})
    monkeypatch.setattr(server, "_pending_approvals", {})
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    monkeypatch.setattr("autopilot_ai.tools.search_web", lambda query, max_results: {
        "query":query, "provider":"DDGS multi-provider metasearch", "count":1, "results":[
            {"rank":1, "title":"Test source", "url":"https://example.org/quote",
             "snippet":"26 December 2024 24K gold price ₹200 per gram."}]})
    app = FastAPI()
    app.include_router(server.app.router)
    app.mount("/", StaticFiles(directory=dist, html=True))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        monkeypatch.setattr(server, "_ALLOWED_ORIGINS", {url})
        http = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=http.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if http.started:
                    break
                time.sleep(.05)
            assert http.started
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.set_default_timeout(8000)
                # Keep a handle to the test connection to simulate a local server disconnect.
                page.add_init_script("""
                  const NativeSocket = window.WebSocket;
                  window.WebSocket = class extends NativeSocket {
                    constructor(...args) { super(...args); window.testSocket = this; }
                  };
                """)
                page.goto(url)
                page.get_by_text("Connected", exact=True).wait_for()
                assert page.get_by_label("Planner").input_value() == "auto"
                box = page.get_by_role("textbox")
                button = lambda name: page.get_by_role("button", name=name, exact=True)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                button("Start Ollama").click()
                page.get_by_text("Online", exact=True).wait_for()
                button("Settings").click()
                settings = page.get_by_role("dialog", name="Settings")
                settings.locator(".ai-connection summary").first.click()
                key = settings.get_by_label("Gemini API key")
                assert key.get_attribute("type") == "password"
                key.fill("dummy-browser-key-for-test")
                settings.get_by_text("Test connection", exact=True).first.click()
                settings.get_by_label("Gemini model").select_option("gemini-test-two")
                button("Save model").click()
                settings.get_by_text("Saved in Windows Credential Manager.").wait_for()
                assert not key.input_value()
                assert "dummy-browser-key" not in page.evaluate("JSON.stringify(localStorage)")
                settings.get_by_label("Default answer provider").select_option("gemini")
                button("Close Settings").click()
                assert page.get_by_label("Planner").input_value() == "gemini"
                page.get_by_label("Planner").select_option("auto")
                page.get_by_text("General questions · Gemini · gemini-test-two", exact=False).wait_for()
                for action in ("Deny", "Share once"):
                    box.fill("Explain machine learning")
                    box.press("Enter")
                    page.get_by_text("Share this text with Gemini?").wait_for()
                    assert not shared
                    button(action).click()
                    if action == "Deny":
                        page.get_by_text("Approval declined.", exact=False).wait_for()
                    else:
                        page.get_by_text("Example cloud answer.").wait_for()
                        page.get_by_text("Gemini · gemini-test-two", exact=True).wait_for()
                assert shared == ["Explain machine learning"]
                hint = page.locator(".compose-note").first
                box.fill("Open Notepad")
                assert "Local app launch" in hint.inner_text()
                box.fill("Tell me gold price of 26/12/2024")
                assert "Public web search" in hint.inner_text()
                box.press("Enter")
                page.get_by_text("Which market should I check", exact=False).wait_for()
                box.fill("in rupees")
                box.press("Enter")
                page.get_by_text("Public web search", exact=True).wait_for()
                page.locator(".answer").filter(has_text="₹200 per gram").wait_for()
                assert shared == ["Explain machine learning"]
                with monkeypatch.context() as planner:
                    planner.setattr(server.providers, "complete", lambda *args:
                                    '{"application":"notepad","action":"tables"}')
                    planner.setattr("autopilot_ai.app_windows._target", lambda ref:
                                    {"title":"Test tab", "editor":14, "pid":55, "handle":11, "created":"test"})
                    planner.setattr("autopilot_ai.app_windows.insert", lambda step: {"characters":123,"saved":False})
                    box.fill("make tables of 1 to 10 in notepad")
                    assert "App planning · Gemini · gemini-test-two" in hint.inner_text()
                    box.press("Enter")
                    page.get_by_text("Share this text with Gemini?").wait_for()
                    button("Share once").click()
                    review = page.get_by_role("region", name="Review operation")
                    review.get_by_text("Planned with Gemini · gemini-test-two").wait_for()
                    review.get_by_text("Notepad · Test tab · PID 55").wait_for()
                    assert "10 x 10 = 100" in review.locator("pre").inner_text()
                    button("Allow once").click()
                    page.get_by_text("Inserted the text in Notepad and left it unsaved.").wait_for()
                    def blocked(name):
                        raise ValueError("Open MCP connections to enable window controls.")
                    planner.setattr(manager, "check_permission", blocked)
                    planner.setattr("autopilot_ai.connectors.windows.available", lambda: object())
                    box.fill("Open Notepad, maximize it, then write the tables of 1 to 10 and do not save")
                    assert "Review each step" in hint.inner_text()
                    box.press("Enter")
                    button("Review connection permissions").wait_for()
                    assert not review.count()
                    planner.setattr(manager, "check_permission", lambda name: None)
                    button("Recheck and review").click()
                    checklist = review.get_by_role("list", name="Task steps")
                    checklist.get_by_text("Awaiting approval").wait_for()
                    assert checklist.get_by_role("listitem").count() == 3
                    assert checklist.get_by_text("Needs approval").count() == 2
                    review.get_by_role("button", name="Deny").click()
                    page.get_by_text("Stopped. No further steps will run.").wait_for()
                    assert page.get_by_role("list", name="Task steps").last.get_by_text("Skipped").count() == 2
                with monkeypatch.context() as backup:
                    def unavailable(*args):
                        raise server.providers.Unavailable("Gemini · Temporary outage")
                    backup.setattr(server.providers, "complete", unavailable)
                    box.fill("Explain optical lenses")
                    box.press("Enter")
                    button("Share once").click()
                    page.get_by_text("Try local Ollama instead?").wait_for()
                    assert not page.get_by_text("An example chat answer.",exact=True).count()
                    button("Use Ollama once").click()
                    page.get_by_text("Approved fallback",exact=False).wait_for()
                button("Settings").click()
                settings.get_by_text("Auto routing",exact=False).click()
                settings.get_by_label("Auto questions").select_option("ollama")
                settings.get_by_label("Auto app planning").select_option("openai")
                settings.get_by_label("Auto fallback").select_option("off")
                settings.get_by_label("AI privacy").select_option("local")
                settings.get_by_text("Cloud AI requests and key tests",exact=False).wait_for()
                assert page.get_by_label("Planner").is_disabled()
                settings.get_by_text("Model usage",exact=False).click()
                settings.get_by_text("3 requests · 1 failed",exact=False).wait_for()
                settings.get_by_label("Usage period").select_option("1")
                button("Clear usage").click()
                button("Confirm clear all usage").click()
                settings.get_by_text("No model requests recorded",exact=False).wait_for()
                settings.get_by_label("Track usage locally").uncheck()
                settings.get_by_text("Usage tracking is paused.",exact=False).wait_for()
                settings.get_by_label("AI privacy").select_option("review")
                settings.get_by_text("Auto routing",exact=False).click()
                assert settings.get_by_label("Auto questions").input_value()=="ollama"
                assert settings.get_by_label("Auto fallback").input_value()=="off"
                assert not settings.get_by_label("Track usage locally").is_checked()
                button("Close Settings").click()
                box.fill("Explain gravity")
                assert "General questions · Ollama" in hint.inner_text()
                box.fill("Make tables in Notepad")
                assert "App planning · Gemini" in hint.inner_text()
                page.get_by_label("Planner").select_option("gemini")
                button("Settings").click()
                settings.locator(".ai-connection summary").first.click()
                button("Remove key").click()
                button("Confirm removal").click()
                settings.get_by_text("Key removed from this PC.").wait_for()
                button("Close Settings").click()
                assert page.get_by_label("Planner").input_value() == "gemini" and not accounts
                box.fill("Explain gravity")
                assert "Check connection" in hint.inner_text()
                box.press("Enter")
                button("Open AI settings").click()
                settings.get_by_text("AI models",exact=True).wait_for()
                assert settings.get_by_label("Default answer provider").input_value()=="gemini"
                settings.get_by_label("Default answer provider").select_option("auto")
                button("Close Settings").click()
                button("New session").click()
                assert page.get_by_label("Planner").input_value()=="auto"
                box.fill("What is a PDF?")
                box.press("Enter")
                page.get_by_text("An example chat answer.", exact=True).wait_for()
                page.locator(".outcome small").filter(has_text="Ollama ·").wait_for()
                assert page.locator(".shell").evaluate("el => el.classList.contains('compact')")
                button("Tasks").click()
                page.get_by_role("dialog", name="Tasks").get_by_text("Answered", exact=False).wait_for()
                page.keyboard.press("Escape")
                page.keyboard.press("Control+k")
                page.get_by_role("dialog", name="Quick launcher").wait_for()
                page.keyboard.press("Escape")
                button("Switch theme").click()
                assert page.locator("html").get_attribute("data-theme") == "light"
                button("Switch theme").click()
                with monkeypatch.context() as desktop:
                    open_pdf = tmp_path / "Atomic habits ( PDFDrive ).pdf"
                    _sample_pdf(open_pdf)
                    title = open_pdf.name + " and 1 more page - Personal - Microsoft Edge"
                    run_goal = server.run_goal
                    def simulate_windows(task, *args, **kwargs):
                        if task == "List open windows":
                            return {"goal":task,"status":"completed","plan":{"tool_name":"mcp_windows_list"},
                                    "tool_result":{"status":"success","output":{
                                        "windows":[{"title":title,"state":"minimized"}],"text":title}},
                                    "verification":{"passed":True,"summary":"Verified test windows."}}
                        return run_goal(task,*args,**kwargs)
                    desktop.setattr(server,"run_goal",simulate_windows)
                    box.fill("List open windows")
                    box.press("Enter")
                    page.get_by_text(title,exact=True).first.wait_for()
                    box.fill("can you summarize that open atomic habit pdf")
                    assert "Document questions · Ollama" in hint.inner_text()
                    box.press("Enter")
                    page.get_by_text("Answer about the sample PDF.",exact=True).wait_for()
                    page.get_by_text("Page 1 of 2").wait_for()
                    box.fill("summarize Atomic habits book")
                    assert "General questions · Ollama" in hint.inner_text()
                    box.press("Enter")
                    page.get_by_text("Book overview from general knowledge. No PDF was read.").wait_for()
                button("New session").click()
                pdf = tmp_path / "sample.pdf"
                _sample_pdf(pdf)
                box.fill("What does sample.pdf say?")
                box.press("Enter")
                page.get_by_text("Answer about the sample PDF.", exact=True).wait_for()
                page.get_by_text("Page 1 of 2").wait_for()
                button("Next page").click()
                button("Text").click()
                page.get_by_text("Second page", exact=True).wait_for()
                page.get_by_label("Find in preview").fill("Second")
                assert page.locator("mark").inner_text() == "Second"
                button("Close preview").click()
                box.fill("What does the page say?")
                box.press("Enter")
                page.get_by_text("View source · Page 2").wait_for()
                button("Previous page").click()
                page.get_by_text("View source · Page 2").click()
                page.get_by_text("Page 2 of 2").wait_for()
                button("New session").click()
                with page.expect_file_chooser() as chooser:
                    button("Quick actions").click()
                    page.get_by_role("button", name="Attach PDF").click()
                chooser.value.set_files(pdf)
                page.get_by_text("Page 1 of 2").wait_for()
                page.get_by_text("Questions use this page.", exact=False).wait_for()
                box.fill("What is this about?")
                box.press("Enter")
                page.get_by_text("View source · Page 1").wait_for()
                box.fill("Save it in Word")
                box.press("Enter")
                button("Review connection permissions").click()
                assert button("Microsoft Office").get_attribute("aria-pressed") == "true"
                assert not manager.settings("office").enabled
                button("Close MCP connections").click()
                button("Remove document").click()
                assert not page.locator(".preview").count()
                button("New session").click()
                button("Browse files").click()
                assert box.input_value() == "List files in workspace"
                assert not page.get_by_text("Task finished", exact=True).count()
                button("Quick actions").click()
                page.get_by_role("dialog", name="Quick actions").get_by_text("Run a command").click()
                assert box.input_value() == "Run dir command in workspace"
                box.fill("unsent draft")
                page.evaluate("window.testSocket.close()")
                button("Reconnect").click()
                page.get_by_text("Connected", exact=True).wait_for()
                assert box.input_value() == "unsent draft"
                button("MCP connections").click()
                panel = page.get_by_role("dialog", name="MCP connections")
                panel.get_by_text("Local Git", exact=True).first.wait_for()
                for service in ("Google Drive", "Gmail"):
                    button(service).click()
                    assert button("Enable connection").is_disabled()
                    button("Sign in with Google").click()
                    panel.get_by_role("alert").wait_for()
                button("GitHub").click()
                assert button("Enable connection").is_enabled()
                panel.get_by_label("Fine-grained GitHub token", exact=False).fill("github_pat_" + "demo" * 12)
                button("Save token").click()
                panel.get_by_text("Saved in Windows Credential Manager", exact=True).wait_for()
                button("Enable connection").click()
                panel.get_by_text("Permissions saved.", exact=False).wait_for()
                assert manager.settings("github").enabled
                button("Disconnect account").click()
                panel.get_by_text("Credentials removed", exact=False).wait_for()
                assert not manager.settings("github").enabled and not accounts
                button("Playwright").click()
                click_permission = page.get_by_label("Follow a named link")
                assert not click_permission.is_checked()
                click_permission.check()
                button("Enable connection").click()
                panel.get_by_text("Permissions saved.", exact=False).wait_for()
                button("Close MCP connections").click()
                box.fill('Click link "Example" on https://1.1.1.1/')
                box.press("Enter")
                page.get_by_text("Approval required", exact=True).wait_for()
                button("Deny").click()
                page.get_by_text("Approval declined.", exact=False).wait_for()
                assert not manager.connections["playwright"].connected
                button("New session").click()
                button("MCP connections").click()
                button("Playwright").click()
                button("Disable").click()
                panel.get_by_text("Connection disabled.").wait_for()
                button("Local Git").click()
                if os.environ.get("AUTOPILOT_RUN_MCP_INTEGRATION") == "1":
                    import subprocess
                    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
                    button("Enable connection").click()
                    panel.get_by_text("Permissions saved.", exact=False).wait_for()
                    button("Test connection").click()
                    panel.get_by_text("Connection verified.", exact=False).wait_for(timeout=45000)
                    button("Close MCP connections").click()
                    box.fill("Git status")
                    box.press("Enter")
                    page.locator(".mcp-result").get_by_text("mcp-config/", exact=False).wait_for()
                    button("MCP connections").click()
                    button("Disable").click()
                    panel.get_by_text("Connection disabled.").wait_for()
                button("Close MCP connections").click()
                button("New session").click()
                if os.environ.get("AUTOPILOT_RUN_MCP_INTEGRATION") == "1":
                    button("MCP connections").click()
                    if os.name == "nt":
                        button("Windows").click()
                        assert not page.get_by_label("Set a named checkbox").is_checked()
                        button("Enable connection").click()
                        panel.get_by_text("Permissions saved.", exact=False).wait_for()
                        button("Test connection").click()
                        panel.get_by_text("Connection verified.", exact=False).wait_for(timeout=45000)
                        button("Disable").click()
                        panel.get_by_text("Connection disabled.").wait_for()
                    button("Microsoft Office").click()
                    write_permission = page.get_by_label("Create or extend Word documents")
                    assert not write_permission.is_checked()
                    write_permission.check()
                    page.get_by_label("Create or edit Excel workbooks").check()
                    button("Enable connection").click()
                    panel.get_by_text("Permissions saved.", exact=False).wait_for()
                    button("Close MCP connections").click()
                    box.fill("Create dashboard.docx with Verified from dashboard")
                    box.press("Enter")
                    page.get_by_text("Approval required", exact=True).wait_for()
                    assert not (tmp_path / "dashboard.docx").exists()
                    button("Allow once").click()
                    page.locator(".mcp-result").get_by_text("Saved dashboard.docx.").wait_for(timeout=45000)
                    assert (tmp_path / "dashboard.docx").exists()
                    box.fill("Read it")
                    box.press("Enter")
                    page.locator(".mcp-result").get_by_text("Verified from dashboard", exact=True).wait_for()
                    desktop = tmp_path / "Test Desktop"
                    desktop.mkdir()
                    monkeypatch.setattr("autopilot_ai.office_save.known_folder", lambda name: desktop)
                    (tmp_path / "budget.xlsx").write_bytes(b"preserve")
                    box.fill("Create budget.xlsx with Item,Cost; Hosting,99 and save it to desktop")
                    box.press("Enter")
                    page.get_by_text("Target · " + str(desktop / "budget.xlsx"), exact=True).wait_for()
                    assert not (desktop / "budget.xlsx").exists()
                    button("Allow once").click()
                    page.locator(".mcp-result").get_by_text("Saved budget.xlsx.").wait_for(timeout=45000)
                    assert (tmp_path / "budget.xlsx").read_bytes() == b"preserve"
                    box.fill("List Approved directories")
                    box.press("Enter")
                    page.get_by_text("Approved dirs: " + str(tmp_path), exact=True).wait_for()
                    box.fill("Show files or search filenames in the approved workspace")
                    box.press("Enter")
                    page.locator(".files").get_by_text("Test Desktop", exact=True).wait_for()
                    button("MCP connections").click()
                    button("Disable").click()
                    panel.get_by_text("Connection disabled.").wait_for()
                    button("Close MCP connections").click()
                    button("New session").click()
                for decision in ("Deny", "Allow once"):
                    box.fill("Create folder reviewed")
                    box.press("Enter")
                    page.get_by_text("Approval required", exact=True).wait_for()
                    assert not (tmp_path / "reviewed").exists()
                    assert button("New session").is_disabled()
                    box.fill("This must stay a draft")
                    box.press("Enter")
                    assert box.input_value() == "This must stay a draft"
                    assert button("Send goal").is_disabled()
                    page.get_by_role("button", name=decision).click()
                    if decision == "Deny":
                        page.get_by_text("Approval declined.", exact=False).wait_for()
                        assert not (tmp_path / "reviewed").exists()
                    else:
                        page.get_by_text("Task finished", exact=True).wait_for()
                        assert (tmp_path / "reviewed").is_dir()
                (tmp_path / "a.txt").write_text("first choice")
                (tmp_path / "b.txt").write_text("second choice")
                box.fill("Find text files")
                box.press("Enter")
                page.get_by_text(str(tmp_path / "b.txt"), exact=True).wait_for()
                box.fill("Read the second one")
                box.press("Enter")
                page.get_by_text("second choice", exact=True).wait_for()
                page.get_by_text(str(tmp_path / "a.txt"), exact=True).wait_for()
                box.fill("Read previous")
                box.press("Enter")
                page.get_by_text("first choice", exact=True).wait_for()
                assert not page.get_by_text("Planning with", exact=False).count()
                button("Inspector").click()
                page.get_by_role("tab", name="verifier").click()
                page.get_by_text("Passed", exact=True).wait_for()
                button("Close inspector").click()
                button("New session").click()
                page.get_by_role("heading", name="What can I help you do?").wait_for()
                search = page.get_by_role("searchbox", name="Search sessions")
                search.fill("no such session")
                page.get_by_text("No matching sessions").wait_for()
                search.fill("a.txt")
                page.locator(".session-item").first.click()
                page.get_by_text("Session history", exact=True).wait_for()
                box.fill("Read next")
                box.press("Enter")
                page.get_by_text("second choice", exact=True).wait_for()
                # Both panels become modal drawers on a narrow screen.
                page.set_viewport_size({"width": 390, "height": 844})
                button("Toggle sessions").click()
                button("Close sessions").wait_for()
                button("MCP connections").click()
                for profile in ("Playwright", "Windows", "Microsoft Office", "GitHub", "Gmail", "Google Drive"):
                    button(profile).click()
                    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
                button("Close MCP connections").click()
                page.keyboard.press("Escape")
                button("Close sessions").wait_for(state="hidden")
                button("Inspector").click()
                button("Close inspector").click()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                button("Toggle sessions").click()
                button("New session").click()
                button("Find PDFs").click()
                assert box.input_value() == "Find PDFs"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                box.fill("Create folder Weekly")
                box.press("Enter")
                button("Pause").click()
                button("Resume review").click()
                assert not (tmp_path / "Weekly").exists()
                button("Allow once").click()
                page.get_by_text("Task finished", exact=True).wait_for()
                button("Toggle sessions").click()
                button("Routines").click()
                page.get_by_label("Routine name").fill("New report")
                page.get_by_label("Routine name").press("Enter")
                page.get_by_role("button", name="New report").click()
                page.get_by_label("New folder in workspace").fill("Monthly")
                assert page.locator("dialog[open]").first.evaluate("el => el.scrollWidth <= el.clientWidth")
                button("Run routine").click()
                button("Allow once").click()
                page.get_by_text("Task finished", exact=True).nth(1).wait_for()
                assert (tmp_path / "Monthly").is_dir()
                button("Toggle sessions").click()
                button("Tasks").click()
                monthly = page.locator(".task-row").filter(has_text="Routine · New report")
                monthly.locator("summary").click()
                monthly.get_by_text("Last verified", exact=False).wait_for()
                monthly.get_by_text("Created · " + str(tmp_path / "Monthly"), exact=True).wait_for()
                button("Close Tasks").click()
                button("Chats").click()
                button("Clear chat").click()
                button("Confirm clear chat").click()
                button("Check setup").click()
                page.get_by_text("Setup check", exact=False).first.click()
                button("Check again").click()
                button("Close Settings").click()
                assert not errors
                browser.close()
        finally:
            manager.close()
            http.should_exit = True
            thread.join(timeout=10)
