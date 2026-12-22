"""Exercise Phase 6.6 with temporary settings, fake accounts and real local stdio."""

import base64
import json
import os
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import httpx
import pytest
from fastapi.testclient import TestClient

from autopilot_ai.agent import execute_steps, run_goal
from autopilot_ai.cli import format_report
from autopilot_ai.connectors import cloud_auth, manager as runtime
from autopilot_ai.connectors.catalog import CLOUD, TOOLS, direct_step
from autopilot_ai.connectors.cloud import Cloud, verify_cloud
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.memory import TaskMemory
from autopilot_ai.policy import PathPolicy
from autopilot_ai.tools import ToolRegistry
from autopilot_ai.web import server

HEADERS = {"Origin": "http://localhost:8000", "X-AutoPilot-MCP": "1"}
CLIENT = {"installed": {"client_id": "123-test.apps.googleusercontent.com", "client_secret": "example-secret",
                        "token_uri": "https://invalid.example/token", "auth_uri": "https://invalid.example/auth"}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "work"
    root.mkdir()
    accounts = {}

    def vault(name, action="read", value=None):
        if action == "save":
            accounts[name] = value
        elif action == "delete":
            accounts.pop(name, None)
        return accounts.get(name)

    manager = runtime.Manager(tmp_path / "config")
    monkeypatch.setattr(cloud_auth, "vault", vault)
    monkeypatch.setattr(runtime, "manager", manager)
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", root)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    try:
        yield manager, root, accounts
    finally:
        manager.close()


def test_account_api_no_secrets_and_disconnect(setup):
    manager, root, accounts = setup
    token = "github_pat_" + "test" * 12
    url = "/api/mcp/github/account"
    settings = {"enabled": True, "allowed_tools": ["mcp_github_repo"]}
    with TestClient(server.app) as client:
        assert client.post(url, json={"token": token}).status_code == 403
        assert client.post(url, json={"token": token}, headers={**HEADERS, "Origin": "https://example.org"}).status_code == 403
        assert not accounts
        assert client.post(url, json={"token": "wrong"}, headers=HEADERS).status_code == 400
        result = client.post(url, json={"token": token}, headers=HEADERS)
        assert result.json()["signed_in"] and not result.json()["enabled"]
        assert token not in result.text
        assert client.put("/api/mcp/github", json=settings, headers=HEADERS).status_code == 200
        assert token not in client.get("/api/mcp").text
        assert token not in (manager.directory / "github.json").read_text()
        assert client.delete(url).status_code == 403
        result = client.delete(url, headers=HEADERS)
        assert not result.json()["enabled"] and not accounts
        assert run_goal("Show GitHub repo org/repo", root)["status"] == "denied"
        settings["allowed_tools"] = ["mcp_gmail_read"]
        assert client.put("/api/mcp/gmail", json=settings, headers=HEADERS).status_code == 400
        result = client.post("/api/mcp/gmail/account", headers=HEADERS, json={"secret": token})
        assert result.status_code == 400 and token not in result.text


@pytest.mark.parametrize("service", ["gmail", "drive"])
def test_google_desktop_loopback_and_refresh(monkeypatch, setup, service):
    import requests

    manager, root, accounts = setup
    tokens = []
    callbacks = []

    def launch(url, **kwargs):
        from urllib.request import urlopen

        auth = urlsplit(url)
        assert auth.hostname == "accounts.google.com"
        query = parse_qs(auth.query)
        assert query["scope"] == [cloud_auth.SCOPES[service]]
        assert query["code_challenge_method"] == ["S256"]
        redirect = query["redirect_uri"][0]
        assert urlsplit(redirect).hostname == "127.0.0.1"
        callback = redirect + "?" + urlencode({"code": "test", "state": query["state"][0]})
        thread = Thread(target=lambda: urlopen(callback, timeout=4).close(), daemon=True)
        thread.start()
        callbacks.append(thread)

    def exchange(_session, request, **kwargs):
        assert request.url == cloud_auth.TOKEN_URI
        tokens.append(request.body)
        response = requests.Response()
        response.request = request
        response.status_code = 200
        response._content = json.dumps({"access_token": "fixture-access", "refresh_token": "fixture-refresh",
                                        "expires_in": 3600, "token_type": "Bearer",
                                        "scope": cloud_auth.SCOPES[service]}).encode()
        return response

    monkeypatch.setattr(webbrowser, "get", lambda *_: type("Browser", (), {"open": staticmethod(launch)}))
    monkeypatch.setattr(requests.Session, "send", exchange)
    manager.set_account(service, CLIENT)
    for callback in callbacks:
        callback.join(5)
    assert "code_verifier" in str(tokens[0])
    assert accounts[service]["refresh_token"] == "fixture-refresh"
    assert "fixture" not in json.dumps(manager.describe(service))
    access = cloud_auth.Access(service)
    assert access.token() == access.token() == "fixture-access"
    assert len(tokens) == 2
    manager.set_account(service, None)
    with pytest.raises(ValueError):
        access.token()


def test_denied_or_invented_requests_never_start_mcp(setup):
    manager, root, accounts = setup
    policy = PathPolicy(root)
    manager.configure("github", runtime.Settings(enabled=True, allowed_tools=["mcp_github_repo"]), policy)
    for goal in ["Show GitHub repo a/..", "Show GitHub repo a/b?foo", "Show GitHub repo x/y/z",
                 "List GitHub issues for org/repo"]:
        assert run_goal(goal, root)["status"] == "denied"
    step = direct_step("Show GitHub repo other/target")
    assert execute_steps("List files", policy, ToolRegistry(policy), [step], "ollama")["status"] == "denied"
    assert manager.connections["github"].thread is None


def test_errors_are_bounded_no_redirects_or_replay(monkeypatch):
    calls = []
    responses = [httpx.Response(302, headers={"Location": "https://example.org/"}),
                 httpx.Response(401, json={"detail": "secret"}), httpx.Response(429),
                 httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))]
    api = Cloud("github")
    api.client.close()
    api.client = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or responses.pop(0)))
    monkeypatch.setattr(api.access, "token", lambda: "dummy")
    for expected in ("network", "auth", "busy", "large"):
        assert api.call("github_repo", repo="a/b") == {"error": expected}
    assert len(calls) == 4
    assert all(r.url.host == "api.github.com" and r.method == "GET" for r in calls)
    assert not api.headers
    api.client.close()


def test_drive_query_escaping_and_mismatched_evidence(monkeypatch):
    api = Cloud("drive")
    monkeypatch.setattr(api.access, "token", lambda: "dummy")
    calls = []
    monkeypatch.setattr(api, "_get", lambda path, params: calls.append(params) or {"files": []})
    args = {"query": "Jo's \\data"}
    result = api.call("drive_search", **args)
    assert calls[0]["q"] == r"trashed = false and name contains 'Jo\'s \\data'"
    assert verify_cloud("mcp_drive_search", args, result)
    assert not verify_cloud("mcp_drive_search", {"query": "else"}, result)
    assert not verify_cloud("mcp_drive_search", args, {**result, "provider": "gmail"})
    api.client.close()


def fixture_response(request):
    assert request.method == "GET" and request.headers["Authorization"] == "Bearer sample"
    path = request.url.path
    if path.endswith(("/user", "/profile", "/about")):
        return httpx.Response(200, json={"ok": True})
    if path.startswith("/repos/"):
        if path.endswith("/issues"):
            data = [{"number": 8, "title": "Fix import"}, {"number": 9, "title": "PR", "pull_request": {}}]
        elif path.endswith("/pulls"):
            data = [{"number": 9, "title": "Code review"}]
        elif path.endswith("/issues/1"):
            data = {"number": 1, "title": "Issue detail", "body": "Description", "state": "open"}
        else:
            data = {"full_name": "octocat/Hello-World", "default_branch": "main", "stargazers_count": 2}
    elif path.endswith("/messages"):
        data = {"messages": [{"id": "18af123"}]}
    elif path.endswith("/messages/18af123"):
        content = b"<script>hidden</script><p>Hello fixture</p>"
        data = {"id": "18af123", "payload": {"headers": [{"name": "Subject", "value": "Account update"}],
                "mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(content).decode()}}}
    elif path.endswith("/files"):
        data = {"files": [{"id": "1abcXYZ", "name": "Budget file"}]}
    elif path.endswith("/files/1abcXYZ"):
        data = {"id": "1abcXYZ", "mimeType": "application/vnd.google-apps.document", "name": "Budget file"}
    elif path.endswith("/export"):
        assert request.url.params["mimeType"] == "text/plain"
        return httpx.Response(200, text="Confidential contents")
    else:
        return httpx.Response(404)
    return httpx.Response(200, json=data)


def fixture_server(name):
    from autopilot_ai.connectors.server import cloud_server

    original = httpx.Client
    httpx.Client = lambda **kw: original(transport=httpx.MockTransport(fixture_response), **kw)
    cloud_auth.Access.token = lambda self: "sample"
    cloud_server(name).run(transport="stdio")


@pytest.mark.mcp_integration
@pytest.mark.skipif(os.getenv("AUTOPILOT_RUN_MCP_INTEGRATION") != "1", reason="enable MCP stdio integration")
@pytest.mark.parametrize("name", CLOUD)
def test_live_cloud_stdio_with_in_memory_provider(setup, name):
    manager, root, accounts = setup
    accounts[name] = {"test": True}
    policy = PathPolicy(root)
    allowed = [key for key, spec in TOOLS.items() if spec.server == name]
    manager.configure(name, runtime.Settings(enabled=True, allowed_tools=allowed), policy)
    conn = manager.connections[name]
    params = conn._parameters()
    params.args = ["-B", "-c", f"import runpy; runpy.run_path('tests/test_cloud.py')['fixture_server']({name!r})"]
    conn._parameters = lambda: params
    manager.test(name, policy)
    thread = conn.thread
    session = ConversationSession(TaskMemory(":memory:"))
    expected = {"github": ["main", "Fix import", "Code review", "Issue detail"],
                "gmail": ["Account update", "Hello fixture"], "drive": ["Budget file", "Confidential contents"]}
    for tool, needle in zip(allowed, expected[name], strict=True):
        goal = TOOLS[tool].example
        report = session.handle(goal, lambda text: run_goal(text, root))
        assert report["status"] == "completed", report
        assert needle in format_report(report)
        assert "hidden" not in format_report(report)
        assert conn.thread is thread
        history = json.dumps(session.memory.get_recent_history(session.session_id))
        assert needle not in history and goal not in history
    manager.configure(name, runtime.Settings(), policy)
    assert not thread.is_alive()


@pytest.mark.parametrize("goal", ["Summarize Gmail message 123", "Draft a reply to Gmail message 123",
                                  "Summarize Google Drive file abc"])
def test_private_summary_or_unsent_reply(setup, monkeypatch, goal):
    manager, root, accounts = setup
    plan = direct_step(goal)
    name = TOOLS[plan.tool_name].server
    accounts[name] = {"test": True}
    manager.configure(name, runtime.Settings(enabled=True, allowed_tools=[plan.tool_name]), PathPolicy(root))

    def read(repo, tool, args):
        return {"provider": name, "operation": tool[4:], "text": "Private content", "request": args, "truncated": False}

    def chat(url, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert "tools" not in kwargs["json"]
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={"message": {"content": "Draft text"}})

    monkeypatch.setattr(manager.connections[name], "call", read)
    monkeypatch.setattr(httpx, "post", chat)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    monkeypatch.setenv("AUTOPILOT_MODEL", "local-model")
    session = ConversationSession(TaskMemory(":memory:"))
    result = session.handle(goal, lambda text: run_goal(text, root))
    assert result["status"] == "completed" and "Draft text" in result["message"]
    history = str(session.memory.get_recent_history(session.session_id))
    assert "Private content" not in history and "Draft text" not in history
    monkeypatch.setenv("OLLAMA_HOST", "https://example.org")
    assert run_goal(goal, root)["status"] == "partially_completed"


def test_local_drives_and_non_cloud_searches_do_not_dispatch():
    for goal in ("Search drive C: for invoices", "Find drive manuals", "Read drive notes.docx",
                 "Search files for Gmail", "Show Git status"):
        step = direct_step(goal)
        assert not step or TOOLS[step.tool_name].server not in CLOUD


@pytest.mark.parametrize("mime,kind", [
    ("application/vnd.google-apps.spreadsheet", "text/csv"),
    ("application/vnd.google-apps.presentation", "text/plain"),
    ("text/markdown", "media"), ("application/zip", None)])
def test_drive_read_formats(monkeypatch, mime, kind):
    api = Cloud("drive")
    calls = []

    def get(path, params, *, media=False):
        calls.append((path, params))
        return "x" * 14000 if media else {"name": "Example", "id": "xyz", "mimeType": mime}

    monkeypatch.setattr(api.access, "token", lambda: "dummy")
    monkeypatch.setattr(api, "_get", get)
    result = api.call("drive_read", file_id="xyz")
    if kind:
        assert len(result["text"]) == 12000 and result["truncated"]
        if kind == "media":
            assert calls[-1] == ("/files/xyz", {"alt": "media"})
        else:
            assert calls[-1] == ("/files/xyz/export", {"mimeType": kind})
    else:
        assert result == {"error": "format"} and len(calls) == 1
    api.client.close()


@pytest.mark.ollama_integration
@pytest.mark.skipif(os.getenv("AUTOPILOT_RUN_OLLAMA_INTEGRATION") != "1", reason="enable local Ollama")
def test_local_model_with_synthetic_message():
    from autopilot_ai.connectors.cloud import answer_from_cloud

    for goal in ("Summarize Gmail message 123", "Draft a reply to Gmail message 123"):
        report = {"status": "completed", "tool_result": {"output": {
            "text": "Meeting update. The team will meet Friday at noon. Please confirm availability.",
            "truncated": False}}}
        answer_from_cloud(goal, report)
        assert report["status"] == "completed" and report["message"].splitlines()[-1].strip()
        assert report["message"].startswith("Summary" if goal.startswith("Summarize") else "Reply draft")
