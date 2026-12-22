"""Exercise the MCP boundary with real stdio processes and disposable resources."""

import json
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from autopilot_ai.agent import run_goal
from autopilot_ai.approvals import resume_preview
from autopilot_ai.cli import format_report
from autopilot_ai.connectors import manager as runtime, verification
from autopilot_ai.connectors.catalog import TOOLS, direct_step
from autopilot_ai.connectors.client import ConnectionErrorMCP
from autopilot_ai.connectors.manager import Manager, Settings
from autopilot_ai.policy import PathPolicy
from autopilot_ai.tools import ToolRegistry
from autopilot_ai.web import server

HEADERS = {"Origin": "http://localhost:8000", "X-AutoPilot-MCP": "1"}
live = pytest.mark.skipif(os.getenv("AUTOPILOT_RUN_MCP_INTEGRATION") != "1", reason="enable local MCP stdio tests")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    workspace.mkdir()
    policy = PathPolicy(workspace)
    manager = Manager(tmp_path / "config")
    monkeypatch.setattr(runtime, "manager", manager)
    monkeypatch.setattr(server, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(server, "load_approved_dirs", lambda: [])
    try:
        yield manager, policy, workspace
    finally:
        manager.close()


def enable(manager, policy, name, repository=""):
    tools = [key for key, spec in TOOLS.items() if spec.server == name]
    manager.configure(name, Settings(enabled=True, repository=repository, allowed_tools=tools), policy)


def git(path, *args):
    subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgSign=false", "-c", "core.hooksPath=" + os.devnull, *args],
                   cwd=path, check=True, capture_output=True)


def test_disabled_is_lazy_and_does_not_affect_native_tools(setup):
    manager, _, root = setup
    for name, spec in TOOLS.items():
        assert direct_step(spec.example).tool_name == name
        assert run_goal(spec.example, root)["status"] == "denied"
    assert all(c.thread is None for c in manager.connections.values())
    assert run_goal("Find PDFs", root)["status"] == "completed"
    assert direct_step("Open https://example.com") is None
    assert direct_step("Run git status") is None


def test_config_rejects_untrusted_origins_and_commands(setup):
    manager, _, _ = setup
    settings = {"enabled": True, "allowed_tools": ["mcp_git_log"]}
    with TestClient(server.app) as client:
        assert {s["id"] for s in client.get("/api/mcp").json()["servers"]} == {"git", "playwright", "office", "windows", "github", "gmail", "drive"}
        for headers in ({}, {**HEADERS, "Origin": "https://example.org"}, {"Origin": HEADERS["Origin"]}):
            assert client.put("/api/mcp/git", json=settings, headers=headers).status_code == 403
        assert client.put("/api/mcp/git", json={**settings, "command": "anything"}, headers=HEADERS).status_code == 422
        assert client.put("/api/mcp/other", json=settings, headers=HEADERS).status_code == 422
        assert client.put("/api/mcp/playwright", json=settings, headers=HEADERS).status_code == 400
        assert client.post("/api/mcp/git/test", headers=HEADERS).status_code == 400
        result = client.put("/api/mcp/git", json=settings, headers=HEADERS).json()
        assert result["status"] == "ready"
        assert Manager(manager.directory).settings("git").allowed_tools == ["mcp_git_log"]
        assert manager.connections["git"].thread is None
        assert client.post("/api/mcp/git/test", headers=HEADERS).status_code == 400
        assert manager.describe("git")["status"] == "error"
        assert manager.describe("git")["logs"][0]["event"] == "Repository check failed"


def test_repo_scope_rechecked_and_revoked(setup, tmp_path):
    manager, policy, root = setup
    git(tmp_path, "init")
    settings = Settings(enabled=True, allowed_tools=["mcp_git_log"], repository=str(tmp_path))
    with pytest.raises(ValueError):
        manager.configure("git", settings, policy)
    manager.configure("git", settings, PathPolicy(root, [tmp_path]))
    assert run_goal("show git log", root)["status"] == "denied"
    assert run_goal("show git status", root, approved_dirs=[tmp_path])["status"] == "denied"
    assert run_goal("show last 999 commits", root, approved_dirs=[tmp_path])["status"] == "denied"
    assert manager.connections["git"].thread is None


def test_invalid_config_and_private_browser_fail_closed(setup):
    manager, policy, root = setup
    enable(manager, policy, "playwright")
    for url in ("http://localhost/", "http://127.0.0.1/", "https://user:secret@example.com/"):
        assert run_goal("Inspect page " + url, root)["status"] == "denied"
    manager._file("playwright").write_text("broken")
    assert manager.describe("playwright")["status"] == "disabled"
    assert run_goal("Inspect page https://example.com", root)["status"] == "denied"
    assert manager.connections["playwright"].thread is None


def test_interactive_permissions_cannot_be_bypassed(setup):
    manager, policy, root = setup
    enable(manager, policy, "playwright")
    goal = 'Click link "Read" on https://1.1.1.1/'
    preview = run_goal(goal, root)
    assert preview["status"] == "approval_required"
    assert ToolRegistry(policy).execute("mcp_browser_click", preview["plan"]["arguments"]).status == "denied"
    manager.configure("playwright", Settings(), policy)
    assert resume_preview(preview, root, [])["status"] == "denied"
    assert manager.connections["playwright"].thread is None


def test_tool_failure_isolated_and_unverified_results_rejected(setup, monkeypatch):
    manager, policy, root = setup
    git(root, "init")
    enable(manager, policy, "git")
    conn = manager.connections["git"]

    def fail(*args):
        raise ConnectionErrorMCP("Unavailable")

    monkeypatch.setattr(conn, "call", fail)
    assert run_goal("Git status", root)["status"] == "failed"
    assert manager.describe("git")["status"] == "error"
    assert run_goal("Find PDFs", root)["status"] == "completed"
    monkeypatch.setattr(conn, "call", lambda *args: {"text": "false result"})
    assert run_goal("Git status", root)["status"] == "failed"


def test_scoped_model_tools(setup):
    from autopilot_ai.langgraph_agent.tools_lc import make_tools
    manager, policy, root = setup
    enable(manager, policy, "git")
    enable(manager, policy, "playwright")

    def names(goal):
        return {t.name for t in make_tools(str(root), goal=goal, policy=policy) if t.name.startswith("mcp_")}

    assert not names("List files")
    assert names("Summarize the git history") == {"mcp_git_log", "mcp_git_status", "mcp_git_diff"}
    assert names("Analyze links on https://example.com") == {"mcp_browser_links", "mcp_browser_snapshot"}


def test_connection_startup_failure_can_recover(setup, monkeypatch):
    manager, policy, root = setup
    enable(manager, policy, "playwright")
    conn = manager.connections["playwright"]

    async def unavailable(ready):
        raise RuntimeError("backend failed")

    monkeypatch.setattr(conn, "_serve", unavailable)
    with pytest.raises(ConnectionErrorMCP):
        manager.test("playwright", policy)
    assert not conn.connected and not conn.thread.is_alive()
    assert manager.describe("playwright")["status"] == "error"
    monkeypatch.setattr(conn, "call", lambda *args: {"tools": []})
    manager.test("playwright", policy)
    assert manager.describe("playwright")["error"] is None
    assert run_goal("Find PDFs", root)["status"] == "completed"


def test_mcp_approval_cannot_run_after_folder_change(setup, tmp_path):
    manager, policy, root = setup
    enable(manager, policy, "playwright")
    preview = run_goal('Fill "Search" with "demo" on https://1.1.1.1/', root)
    assert preview["status"] == "approval_required"
    assert resume_preview(preview, root, [tmp_path])["status"] == "denied"
    assert not manager.connections["playwright"].connected


@pytest.mark.mcp_integration
@live
def test_git_stdio_reuse_idle_restart_and_disable(setup):
    manager, policy, root = setup
    git(root, "init")
    file = root / "a.txt"
    file.write_text("original")
    git(root, "add", "a.txt")
    git(root, "commit", "-m", "test fixture")
    file.write_text("edited")
    enable(manager, policy, "git")
    conn = manager.connections["git"]
    with TestClient(server.app) as client:
        response = client.post("/api/mcp/git/test", headers=HEADERS)
        assert response.json()["status"] == "connected", response.text
        first = conn.thread
        for goal, expected in (("Show git status", "a.txt"), ("Show last 1 commit", "test fixture"),
                               ("git diff", "+edited")):
            report = run_goal(goal, root)
            assert report["verification"]["passed"], report
            assert expected in format_report(report)
            assert first is conn.thread
        assert "edited" not in json.dumps(manager.describe("git"))
        conn.idle_seconds = 0.2
        manager.test("git", policy)
        first.join(10)
        assert not first.is_alive()
        assert run_goal("Git status", root)["status"] == "completed"
        second = conn.thread
        assert second is not first
        manager.configure("git", Settings(), policy)
        assert not second.is_alive()


@pytest.mark.mcp_integration
@live
def test_playwright_stdio_interactions(setup, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    manager, policy, root = setup
    count = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            count.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<title>Demo</title><h1>Fixture</h1><a href="/read">Read</a>'
                             b'<form><label>Search<input type="text"></label></form>')

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{http.server_port}"
    # Substitute only this fixture origin in both test processes, never in production.
    def local(target, *args):
        assert target.startswith(url + "/")
        return target

    monkeypatch.setattr(runtime, "_validate_public_url", local)
    monkeypatch.setattr(verification, "_validate_public_url", local)
    conn = manager.connections["playwright"]
    params = conn._parameters()
    params.args = ["-B", "-c", f"""
from autopilot_ai.connectors import server, browser_reader
def local(target, *args):
    assert target.startswith({url!r} + '/')
    return target
browser_reader._validate_public_url = local
server.playwright_server().run(transport='stdio')
"""]
    monkeypatch.setattr(conn, "_parameters", lambda: params)
    try:
        enable(manager, policy, "playwright")
        manager.test("playwright", policy)
        snapshot = run_goal(f"Inspect page {url}/", root)
        assert snapshot["status"] == "completed", snapshot
        assert snapshot["tool_result"]["output"]["headings"] == ["Fixture"]
        links = run_goal(f"List links on {url}/", root)
        assert links["tool_result"]["output"]["links"] == [{"url": url + "/read", "title": "Read"}]
        for goal in ('Click link "Read"', 'Fill "Search" with "example"'):
            before = len(count)
            preview = run_goal(f"{goal} on {url}/", root)
            assert preview["status"] == "approval_required" and len(count) == before
            result = resume_preview(preview, root, [])
            assert result["status"] == "completed", result
        assert count == ["/", "/", "/", "/read", "/"]
    finally:
        http.shutdown()
        http.server_close()
        thread.join(5)
