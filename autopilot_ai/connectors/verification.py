"""Check MCP evidence in the host. Do not issue a second click or fill."""

from pathlib import Path
from urllib.parse import urlsplit

from ..browser import _validate_public_url
from ..contracts import ToolResult, Verification
from . import manager
from .catalog import CLOUD, TOOLS
from .git_reader import inspect_git


def verify_mcp(policy, name: str, args: dict, result: ToolResult) -> Verification:
    if result.status != "success":
        return Verification(passed=False, summary="MCP operation did not complete.",
                            evidence={"error": result.error_code})
    data = result.output
    try:
        authorization = manager.manager.authorize(policy, name, args, published=True)
        if TOOLS[name].server in CLOUD:
            from .cloud import verify_cloud
            if not verify_cloud(name, args, data):
                raise ValueError("Unexpected cloud response.")
            return Verification(passed=True, summary="Checked the provider, request and result format.",
                                evidence={"provider": data["provider"], "truncated": data["truncated"]})
        if TOOLS[name].server == "office":
            from .office import verify_office
            if not verify_office(authorization.target, name, args, data):
                raise ValueError("Office document changed.")
            return Verification(passed=True, summary="Reopened the Office file and verified its contents.",
                                evidence={"path": data["path"], "sha256": data["sha256"]})
        if TOOLS[name].server == "windows":
            from .windows import verify_windows
            if not verify_windows(name, args, data):
                raise ValueError("Window identity or state changed.")
            return Verification(passed=True, summary="Confirmed with a fresh Windows observation.",
                                evidence={"handle": data.get("handle"), "state": data.get("state")})
        if TOOLS[name].server == "git":
            fresh = inspect_git(Path(authorization.root), name, **args)
            if fresh != data:
                raise ValueError("Repository output changed during verification.")
            return Verification(passed=True, summary="Verified against a fresh read of the local repository.",
                                evidence={"repository": authorization.root, "truncated": data["truncated"]})
        final = _validate_public_url(data["url"])
        if (data["requested_url"] != args["url"] or not isinstance(data["http_status"], int)
                or not 200 <= data["http_status"] < 300 or not isinstance(data["title"], str)
                or not isinstance(data["text"], str) or len(data["text"]) > 4000):
            raise ValueError("Page details did not match the request.")
        if name == "mcp_browser_links":
            links = data["links"]
            if not isinstance(links, list) or len(links) > 25 or not all(
                isinstance(row["title"], str) and urlsplit(row["url"]).scheme in ("http", "https")
                and urlsplit(row["url"]).hostname for row in links
            ):
                raise ValueError("Invalid link list.")
        elif name == "mcp_browser_snapshot":
            if not isinstance(data["headings"], list) or not all(isinstance(s, str) for s in data["headings"]):
                raise ValueError("Invalid headings.")
        elif name == "mcp_browser_click":
            target = _validate_public_url(data["target"])
            if data["label"] != args["label"] or urlsplit(target).netloc != urlsplit(final).netloc:
                raise ValueError("Link destination could not be confirmed.")
        elif name == "mcp_browser_fill":
            if data["label"] != args["label"] or data["matched"] is not True or data["submitted"] is not False:
                raise ValueError("Text field preview did not match.")
        return Verification(passed=True, summary="Checked the browser response, destination and requested operation.",
                            evidence={"url": final, "http_status": data["http_status"], "tool": name})
    except Exception:  # OS and document parsers can fail if the resource changes after execution.
        return Verification(passed=False, summary="MCP evidence was missing, changed or outside current permissions.")
