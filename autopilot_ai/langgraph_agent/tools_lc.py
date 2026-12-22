"""LangChain wrappers around AutoPilot's validated and verified tool registry."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool, tool
from autopilot_ai.connectors import manager as mcp_runtime
from autopilot_ai.connectors.catalog import TOOLS as MCP_TOOLS

from autopilot_ai.approved_dirs import load_approved_dirs
from autopilot_ai.agent import execute_steps, tool_step
from autopilot_ai.policy import PathPolicy, PolicyError
from autopilot_ai.tools import ToolRegistry
from autopilot_ai.scopes import _resolve_search_scope


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _relative_approved_path(path: str, policy: PathPolicy) -> tuple[str, int]:
    """Convert an exact observed absolute path into an approved-root-relative path."""
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and not candidate.drive:
        if ".." in candidate.parts:
            raise PolicyError("Parent-directory traversal is not allowed in approved paths.")
        parts = candidate.parts
        if len(parts) > 1:
            alias_index = next(
                (index for index, root in enumerate(policy.approved_roots) if parts[0].casefold() == root.name.casefold()),
                None,
            )
            if alias_index is not None:
                # Prefer a real workspace-relative path if one exists; otherwise
                # interpret a configured root name (for example Downloads) as
                # an approved-root alias.
                workspace_candidate = policy.resolve_path(path, 0)
                if not workspace_candidate.exists():
                    root_relative = str(Path(*parts[1:]))
                    policy.resolve_path(root_relative, alias_index)
                    return root_relative, alias_index
        return path, 0
    resolved = candidate.resolve(strict=True)
    for root_index, root in enumerate(policy.approved_roots):
        try:
            return str(resolved.relative_to(root)), root_index
        except ValueError:
            continue
    raise PolicyError("The requested path is outside the approved directories.")


def make_tools(workspace: str, *, goal: str = "", policy: PathPolicy | None = None):
    """Expose the shared executor to a model without granting approval authority."""
    policy = policy or PathPolicy(Path(workspace), load_approved_dirs())
    registry = ToolRegistry(policy)
    recent_search_matches: list[str] = []

    def execute(name: str, arguments: dict[str, Any]) -> str:
        report = execute_steps(goal, policy, registry, [tool_step(name, arguments)],
                               "langgraph_react", resolved=True, inspection_only=True)
        status = report["status"]
        if status == "approval_required":
            return _json({**report, "requires_approval": True})
        return _json({
            "status": "success" if status == "completed" else status,
            "tool_name": name, "arguments": report.get("plan", {}).get("arguments", arguments),
            "tool_result": report.get("tool_result"), "verification": report.get("verification"),
            "attempts": report.get("attempts", 1),
            "message": report.get("message") or report.get("question") or "",
        })

    def readable_result_path(requested_path: str) -> tuple[str, int] | None:
        """Resolve follow-up reads only to real approved files or verified search results."""
        normalized: tuple[str, int] | None = None
        try:
            candidate_path, candidate_root = _relative_approved_path(requested_path, policy)
            candidate = policy.resolve_path(candidate_path, candidate_root)
            if candidate.is_file() and not candidate.is_symlink():
                normalized = (candidate_path, candidate_root)
        except (OSError, RuntimeError, ValueError):
            pass
        if normalized is not None:
            return normalized

        if not recent_search_matches:
            return None
        requested_name = Path(requested_path.replace("\\", "/")).name.casefold()
        exact_matches = [
            result_path for result_path in recent_search_matches
            if Path(result_path).name.casefold() == requested_name
        ]
        if len(exact_matches) == 1:
            selected = exact_matches[0]
        else:
            return None
        try:
            relative_path, root_index = _relative_approved_path(selected, policy)
            resolved = policy.resolve_path(relative_path, root_index)
        except (OSError, RuntimeError, ValueError):
            return None
        return (relative_path, root_index) if resolved.is_file() and not resolved.is_symlink() else None

    @tool
    def list_directory(path: str | None = None) -> str:
        """List entries immediately inside the primary approved workspace. Leave path blank for its root."""
        safe_path = path.strip() if isinstance(path, str) and path.strip() else "."
        return execute("list_directory", {"path": safe_path})

    @tool
    def search_files(query: str | None = None, path: str | None = None, match_mode: str | None = None, extensions: str | None = None, max_results: int | None = None) -> str:
        """Find filenames in approved folders. Use query for a name, or extensions as comma-separated suffixes like '.pdf,.docx'. Use list_directory to list files without a search filter."""
        query = query if isinstance(query, str) else ""
        selected_path = path.strip() if isinstance(path, str) and path.strip() else "."
        match_mode = match_mode if match_mode in {"exact", "contains"} else "contains"
        extensions = extensions if isinstance(extensions, str) else ""
        max_results = max_results if isinstance(max_results, int) and not isinstance(max_results, bool) else 50
        recent_search_matches.clear()
        try:
            scope = _resolve_search_scope(policy, {
                "path": selected_path, "root_index": None if selected_path == "." else 0,
            })
        except (ValueError, RuntimeError, OSError) as exc:
            return _json({"status": "denied", "message": str(exc)})
        response = execute("search_files", {
            **scope, "query": query, "match_mode": match_mode,
            "extensions": [item.strip() for item in extensions.split(",") if item.strip()],
            "max_results": max_results,
        })
        try:
            payload = json.loads(response)
            result = payload.get("tool_result", {})
            verification = payload.get("verification", {})
            matches = result.get("output", {}).get("matches", [])
            if (
                result.get("status") == "success"
                and verification.get("passed") is True
                and isinstance(matches, list)
            ):
                recent_search_matches.extend(path for path in matches if isinstance(path, str))
        except (AttributeError, json.JSONDecodeError, TypeError):
            pass
        return response

    @tool
    def semantic_search(query: str, n_results: int = 5) -> str:
        """Find approved files by the meaning of their indexed contents, returning snippets."""
        return execute("semantic_search", {"query": query, "n_results": n_results, "min_score": 0.30})

    @tool
    def read_file_contents(path: str, max_characters: int = 8000) -> str:
        """Read supported text or PDF content from a relative path or exact path returned by search."""
        resolved = readable_result_path(path)
        if resolved is None:
            return _json({
                "status": "denied",
                "message": "The requested read path is not an existing approved file or a verified recent search result.",
                "tool_name": "read_file_contents",
            })
        relative_path, root_index = resolved
        return execute("read_file_contents", {
            "path": relative_path, "root_index": root_index, "max_characters": max_characters, "page_number": None,
        })

    @tool
    def search_web(query: str, max_results: int = 5) -> str:
        """Search public web results and return titles, snippets and URLs."""
        return execute("search_web", {"query": query, "max_results": max_results})

    @tool
    def open_webpage(url: str) -> str:
        """Read visible text from a public HTTP or HTTPS page without clicking or submitting forms."""
        return execute("open_webpage", {"url": url})

    @tool
    def inspect_active_window(max_controls: int = 60) -> str:
        """Inspect the active Windows window using supported UI Automation or screenshot fallback."""
        return execute("inspect_active_window", {"max_controls": max_controls, "screenshot_fallback": True})

    @tool
    def write_file(path: str, content: str, mode: str = "create_new") -> str:
        """Create or update a text file in the workspace. Requires explicit approval."""
        return execute("write_file", {"path": path, "content": content, "mode": mode, "root_index": 0})

    @tool
    def copy_file(source_path: str, destination_path: str) -> str:
        """Copy a file returned by search to a new workspace path. Requires approval."""
        try:
            relative_source, source_root_index = _relative_approved_path(source_path, policy)
        except (OSError, RuntimeError, ValueError) as exc:
            return _json({"status": "denied", "message": str(exc), "tool_name": "copy_file"})
        return execute("copy_file", {
            "source_path": relative_source, "destination_path": destination_path, "source_root_index": source_root_index,
        })

    @tool
    def create_directory(path: str) -> str:
        """Create a directory in the workspace. Requires explicit approval."""
        return execute("create_directory", {"path": path})

    @tool
    def desktop_action(action_type: str, x: int | None = None, y: int | None = None, text: str | None = None, keys: list[str] | None = None) -> str:
        """Perform one bounded desktop click or keyboard action. Requires approval."""
        return execute("desktop_action", {
            "action_type": action_type, "x": x, "y": y, "text": text, "keys": keys or [],
        })

    @tool
    def launch_app(app_name: str, arguments: list[str] | None = None) -> str:
        """Launch an installed Windows application. Requires explicit approval."""
        return execute("launch_app", {"app_name": app_name, "arguments": arguments or []})

    @tool
    def run_command(command: str, working_dir: str = ".", timeout_seconds: int = 30) -> str:
        """Run only a safe allowlisted inspection command in the workspace."""
        return execute("run_command", {
            "command": command, "working_dir": working_dir, "root_index": 0, "timeout_seconds": timeout_seconds,
        })

    @tool
    def finish(answer: str) -> str:
        """Finish the task with a summary grounded in tool observations."""
        return answer

    available = [
        list_directory, search_files, semantic_search, read_file_contents, search_web,
        open_webpage, inspect_active_window, write_file, copy_file, create_directory,
        desktop_action, launch_app, run_command, finish,
    ]
    goal_lower = goal.casefold()
    web_search_requested = bool(re.search(
        r"\b(?:search|look\s+up|google)\b.{0,60}\b(?:the\s+)?(?:web|internet|online|google)\b|\bweb\s+search\b",
        goal_lower,
    ))
    webpage_requested = bool(
        re.search(r"https?://", goal_lower)
        or re.search(r"\b(?:open|visit|read|summarize)\b.{0,40}\b(?:website|webpage|web\s+page|site|url)\b", goal_lower)
    )
    if not web_search_requested:
        available.remove(search_web)
    if not webpage_requested:
        available.remove(open_webpage)
    # Only relevant read tools are advertised. Interactive browser actions require
    # exact user-supplied labels and go through the deterministic preview path.
    def mcp_tool(name, spec):
        def call(**kwargs):
            if spec.server == "playwright" and kwargs.get("url") not in urls:
                return _json({"status": "denied", "message": "Use a URL supplied in the task."})
            if spec.server == "office" and kwargs.get("path") not in office_paths:
                return _json({"status": "denied", "message": "Use an Office file named in the task."})
            if name == "mcp_windows_inspect" and kwargs.get("title") not in titles:
                return _json({"status": "denied", "message": "Use a window title quoted in the task."})
            return execute(name, kwargs)
        return StructuredTool.from_function(func=call, name=name, description=spec.description,
                                            args_schema=spec.schema)

    urls = set(re.findall(r"https?://[^\s<>\"']+", goal))
    office_paths = {quoted or plain for quoted, plain in re.findall(
        r'"([^"\r\n]+\.(?:docx|xlsx|pptx))"|(?:^|\s)([^\s"]+\.(?:docx|xlsx|pptx))\b', goal, re.I)}
    titles = set(re.findall(r'\bwindow\s+"([^"\r\n]+)"', goal, re.I))
    list_windows = re.search(r"\b(?:list|show|enumerate)\s+(?:all\s+)?(?:(?:open|visible)\s+)?windows\b", goal_lower)
    eligible = []
    if office_paths:
        eligible.append("office")
    if titles or list_windows:
        eligible.append("windows")
    if re.search(r"\b(?:git|repository|commits?|repo)\b", goal_lower):
        eligible.append("git")
    if urls and re.search(r"\b(?:playwright|links|headings|snapshot)\b", goal_lower):
        eligible.append("playwright")
    for server in eligible:
        try:
            config = mcp_runtime.manager.settings(server)
        except ValueError:
            continue
        if config.enabled:
            available.extend(mcp_tool(name, spec) for name, spec in MCP_TOOLS.items()
                             if spec.server == server and not spec.approval and name in config.allowed_tools
                             and (name != "mcp_windows_list" or list_windows)
                             and (name != "mcp_windows_inspect" or titles))
    return available
