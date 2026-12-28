"""One reviewed Office export to a named Windows folder. No persistent folder grants."""

from pathlib import Path
import re

from .connectors.catalog import OFFICE_WRITERS, direct_step
from .intent import office_save_request
from .policy import PathPolicy
from .tools import ToolRegistry


def known_folder(name: str) -> Path:
    # Ask Windows so a Desktop redirected into OneDrive is respected.
    try:
        from win32com.shell import shell
        import pywintypes
    except ImportError as exc:
        raise ValueError("Windows folder integration is unavailable. Try the workspace.") from exc
    try:
        ids = {"desktop": shell.FOLDERID_Desktop, "documents": shell.FOLDERID_Documents,
               "downloads": shell.FOLDERID_Downloads}
        path = Path(shell.SHGetKnownFolderPath(ids[name], 0, None))
    except (pywintypes.com_error, KeyError, OSError, RuntimeError) as exc:
        raise ValueError("Windows could not locate that folder. Try saving in the workspace.") from exc
    if not path.is_absolute() or path.drive.startswith("\\\\") or not path.is_dir():
        raise ValueError("Choose a local Windows folder or the workspace.")
    return path.resolve(strict=True)


def _destination(policy, folder):
    if folder == "workspace":
        return policy.approved_root
    if folder not in {"desktop", "documents", "downloads"}:
        raise ValueError("Where should I save it? Specify Desktop, Documents, Downloads or workspace.")
    return known_folder(folder)


def _creation(command):
    step = direct_step(command)
    if (not step or step.tool_name not in OFFICE_WRITERS.values()
            or set(step.arguments) != {"path", "content"}):
        raise ValueError("Use a new Office filename and include the content to write.")
    filename = step.arguments["path"]
    if not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]+', filename) or Path(filename).is_reserved():
        raise ValueError("Use just a filename, then specify one destination folder.")
    return step


def preview_save(goal, policy, command, folder):
    from .agent import execute_steps

    try:
        step = _creation(command)
        if folder not in {"desktop", "documents", "downloads", "workspace"}:
            return {"goal": goal, "status": "clarification_required", "candidate_kind": "office_destination",
                    "question": "Choose where to save the new file. You can review it before anything is written.",
                    "candidates": ["Desktop", "Documents", "Downloads", "Workspace"]}
        root = _destination(policy, folder)
        scoped = PathPolicy(root)
        requested = Path(step.arguments["path"])
        filename = requested.name
        for number in range(2, 102):
            if not (root / filename).exists():
                break
            filename = f"{requested.stem}-{number}{requested.suffix}"
        step = step.model_copy(update={"arguments": {**step.arguments, "path": filename}})
    except (OSError, ValueError, RuntimeError) as exc:
        return {"goal": goal, "status": "clarification_required", "question": str(exc)}

    # Never pass a prior approval through to an export, even on a CLI retry.
    report = execute_steps(goal, scoped, ToolRegistry(scoped), [step], "mcp")
    if report["status"] == "approval_required":
        report["approved_roots"] = [str(path) for path in policy.approved_roots]
        report["office_destination"] = folder
        conflict = f"{requested.name} already exists. I suggest {filename}. " if filename != requested.name else ""
        report["message"] = conflict + "Allow this new file only. Existing files and folder permissions stay unchanged."
    return report


def finish_save(preview, policy):
    from .agent import execute_steps

    goal = preview["goal"]
    denied = {"goal": goal, "status": "denied",
              "message": "The destination or file changed. Ask again for a new preview."}
    parsed = office_save_request(goal)
    if not parsed or parsed[1] != preview["office_destination"]:
        return denied
    try:
        original = _creation(parsed[0])
        root = _destination(policy, parsed[1])
        scoped = PathPolicy(root)
        filename = preview["plan"]["arguments"]["path"]
        requested = Path(original.arguments["path"])
        if (filename != requested.name and filename not in
                {f"{requested.stem}-{n}{requested.suffix}" for n in range(2, 102)}):
            return denied
        target = scoped.resolve_new_path(filename)
        if str(target) != preview["resolved_path"] or target.exists():
            return denied
        registry = ToolRegistry(scoped)
        args = registry.validate_arguments(original.tool_name, {**original.arguments, "path": filename})
        if preview["plan"]["tool_name"] != original.tool_name or preview["plan"]["arguments"] != args:
            return denied
    except (OSError, ValueError, RuntimeError):
        return denied
    step = original.model_copy(update={"arguments": args})
    result = execute_steps(goal, scoped, registry, [step], "mcp", approved=True, resolved=True)
    if result["status"] == "completed":
        result["message"] = f"Saved and verified {target}"
    return result
