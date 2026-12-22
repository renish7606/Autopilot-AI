"""Bundled stdio MCP servers. Only the host supplies the fixed launch profile."""

from contextlib import asynccontextmanager
from pathlib import Path
import sys
from typing import Any

from mcp.server.fastmcp import FastMCP

from .catalog import CLOUD
from .browser_reader import inspect_page
from .git_reader import inspect_git


def git_server(root: Path) -> FastMCP:
    app = FastMCP("AutoPilot Git", log_level="ERROR")

    @app.tool()
    def git_status() -> dict[str, Any]:
        """Show branch and working tree status."""
        return inspect_git(root, "mcp_git_status")

    @app.tool()
    def git_log(limit: int = 5) -> dict[str, Any]:
        """Read recent commit subjects."""
        return inspect_git(root, "mcp_git_log", limit)

    @app.tool()
    def git_diff() -> dict[str, Any]:
        """Show staged and unstaged changes."""
        return inspect_git(root, "mcp_git_diff")

    return app


def playwright_server() -> FastMCP:
    from playwright.async_api import async_playwright

    browser = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal browser
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True, timeout=10000)
            try:
                yield {}
            finally:
                await browser.close()

    app = FastMCP("AutoPilot Playwright", lifespan=lifespan, log_level="ERROR")

    @app.tool()
    async def browser_snapshot(url: str) -> dict[str, Any]:
        """Read a public document and its headings."""
        return await inspect_page(browser, "mcp_browser_snapshot", url)

    @app.tool()
    async def browser_links(url: str) -> dict[str, Any]:
        """Extract links from a public document."""
        return await inspect_page(browser, "mcp_browser_links", url)

    @app.tool()
    async def browser_click(url: str, label: str) -> dict[str, Any]:
        """Follow a named same-host link in an isolated tab."""
        return await inspect_page(browser, "mcp_browser_click", url, label)

    @app.tool()
    async def browser_fill(url: str, label: str, value: str) -> dict[str, Any]:
        """Preview filling a non-secret text field without submitting."""
        return await inspect_page(browser, "mcp_browser_fill", url, label, value)

    return app


def office_server(root: Path) -> FastMCP:
    # Load native dependencies before the SDK starts blocking stdio reader threads.
    # Importing NumPy through openpyxl during a call can deadlock on Windows.
    import openpyxl, docx, pptx, defusedxml  # noqa: F401
    from .office import checked_path, read_office, write_office
    from ..policy import PathPolicy

    app = FastMCP("AutoPilot Microsoft Office", log_level="ERROR")

    @app.tool()
    def office_read(path: str) -> dict[str, Any]:
        """Read a bounded Office Open XML document."""
        _, target = checked_path(PathPolicy(root), path)
        return read_office(target)

    @app.tool()
    def word_write(path: str, content: str, source: str = "", source_digest: str = "") -> dict[str, Any]:
        """Publish a new Word document with the reviewed paragraphs."""
        return write_office(root, "mcp_word_write", dict(path=path, content=content, source=source, source_digest=source_digest))

    @app.tool()
    def excel_write(path: str, content: str, source: str = "", source_digest: str = "", cell: str = "") -> dict[str, Any]:
        """Publish a new Excel workbook with the reviewed rows or cell."""
        return write_office(root, "mcp_excel_write", dict(path=path, content=content, source=source, source_digest=source_digest, cell=cell))

    @app.tool()
    def powerpoint_write(path: str, content: str, source: str = "", source_digest: str = "") -> dict[str, Any]:
        """Publish a new PowerPoint presentation with the reviewed slides."""
        return write_office(root, "mcp_powerpoint_write", dict(path=path, content=content, source=source, source_digest=source_digest))

    return app


def windows_server() -> FastMCP:
    from .windows import available, execute_windows
    available()
    app = FastMCP("AutoPilot Windows", log_level="ERROR")

    @app.tool()
    def windows_list() -> dict[str, Any]:
        """List visible top-level windows."""
        return execute_windows("mcp_windows_list", {})

    @app.tool()
    def windows_inspect(title: str) -> dict[str, Any]:
        """List control labels for an exact title."""
        return execute_windows("mcp_windows_inspect", {"title": title})

    @app.tool()
    def windows_state(title: str, action: str, handle: int, pid: int) -> dict[str, Any]:
        """Change the reviewed window state."""
        return execute_windows("mcp_windows_state", dict(title=title, action=action, handle=handle, pid=pid))

    @app.tool()
    def windows_check(title: str, label: str, checked: bool, handle: int, pid: int) -> dict[str, Any]:
        """Set the state of a standard Windows checkbox."""
        return execute_windows("mcp_windows_check", dict(title=title, label=label, checked=checked, handle=handle, pid=pid))

    return app


def cloud_server(server: str) -> FastMCP:
    from .cloud import Cloud

    api = Cloud(server)

    @asynccontextmanager
    async def lifespan(_):
        try:
            yield {}
        finally:
            api.client.close()

    app = FastMCP("AutoPilot " + CLOUD[server], log_level="ERROR", lifespan=lifespan)

    @app.tool()
    def cloud_probe() -> dict[str, Any]:
        """Check API availability without returning profile data."""
        return api.call("probe")

    if server == "github":
        @app.tool()
        def github_repo(repo: str) -> dict[str, Any]:
            return api.call("github_repo", repo=repo)

        @app.tool()
        def github_issues(repo: str) -> dict[str, Any]:
            return api.call("github_issues", repo=repo)

        @app.tool()
        def github_pulls(repo: str) -> dict[str, Any]:
            return api.call("github_pulls", repo=repo)

        @app.tool()
        def github_item(repo: str, number: int) -> dict[str, Any]:
            return api.call("github_item", repo=repo, number=number)
    elif server == "gmail":
        @app.tool()
        def gmail_search(query: str) -> dict[str, Any]:
            return api.call("gmail_search", query=query)

        @app.tool()
        def gmail_read(message_id: str) -> dict[str, Any]:
            return api.call("gmail_read", message_id=message_id)
    else:
        @app.tool()
        def drive_search(query: str) -> dict[str, Any]:
            return api.call("drive_search", query=query)

        @app.tool()
        def drive_read(file_id: str) -> dict[str, Any]:
            return api.call("drive_read", file_id=file_id)
    return app


if __name__ == "__main__":
    if sys.argv[1] == "git":
        git_server(Path(sys.argv[2])).run(transport="stdio")
    elif sys.argv[1] == "playwright":
        playwright_server().run(transport="stdio")
    elif sys.argv[1] == "office":
        office_server(Path(sys.argv[2])).run(transport="stdio")
    elif sys.argv[1] == "windows":
        windows_server().run(transport="stdio")
    elif sys.argv[1] in CLOUD:
        cloud_server(sys.argv[1]).run(transport="stdio")
