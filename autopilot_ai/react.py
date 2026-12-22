"""Bounded evidence-driven file workflow for iterative search, read, and copy."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from .agent import execute_steps, tool_step
from .policy import PathPolicy, PolicyError
from .tools import ToolRegistry


@dataclass(frozen=True)
class FileWorkflow:
    extension: str
    source_folder: str
    phrase: str
    destination_folder: str


_WORKFLOW = re.compile(
    r"^\s*(?:please\s+)?find\s+(?:all\s+)?(?P<kind>pdfs?|text\s+files?)\s+"
    r"in\s+(?P<source>.+?),\s*(?:check|see|read)\s+which\s+ones?\s+mention(?:s)?\s+"
    r"(?P<phrase>['\"]?[^,'\".!?]+?['\"]?),?\s+and\s+copy\s+them\s+to\s+(?P<destination>.+?)\s*[.!]?\s*$",
    re.IGNORECASE,
)


def parse_file_workflow(goal: str) -> FileWorkflow | None:
    """Recognize the supported iterative file-inspection workflow."""
    match = _WORKFLOW.fullmatch(goal)
    if not match:
        return None
    kind = " ".join(match.group("kind").casefold().split())
    extension = ".pdf" if kind in {"pdf", "pdfs"} else ".txt"
    source = match.group("source").strip().strip("\"'")
    phrase = match.group("phrase").strip().strip("\"'").strip()
    destination = match.group("destination").strip().strip("\"'").rstrip(".")
    if not source or not phrase or not destination:
        return None
    return FileWorkflow(extension, source, phrase, destination)


def run_file_workflow(
    goal: str,
    policy: PathPolicy,
    registry: ToolRegistry,
    approved: bool,
) -> dict[str, Any] | None:
    """Run a bounded search/read/filter/copy loop; return None for other requests."""
    workflow = parse_file_workflow(goal)
    if workflow is None:
        return None

    observations: list[dict[str, Any]] = []
    search = tool_step("search_files", {"path": workflow.source_folder, "root_index": 0,
                                         "extensions": [workflow.extension], "max_results": 100})
    found = execute_steps(goal, policy, registry, [search], "react_bounded")
    if "tool_result" not in found:
        return found
    observations.append({"action": "search_files", **found})
    if found["status"] != "completed":
        return _report(goal, found["status"], observations,
                       "Search failed or was incomplete, so no files were copied.")

    matches = found["tool_result"]["output"]["matches"]
    selected: list[tuple[Path, int]] = []
    for match_path in matches:
        read = tool_step("read_file_contents", {"path": match_path, "max_characters": 50000})
        inspected = execute_steps(goal, policy, registry, [read], "react_bounded")
        observations.append({"action": "read_file_contents", "path": match_path, **inspected})
        if inspected["status"] != "completed":
            return _report(goal, "partially_completed", observations, f"Could not verify reading {match_path}.")
        output = inspected["tool_result"]["output"]
        if output.get("truncated"):
            return _report(goal, "partially_completed", observations, f"{match_path} exceeded the read limit. No files were copied.")
        if workflow.phrase.casefold() in output["content"].casefold():
            selected.append((Path(match_path), inspected["plan"]["arguments"]["root_index"]))

    destination_text = workflow.destination_folder.replace("\\", "/")
    primary_name = policy.approved_root.name
    if destination_text.casefold().startswith(primary_name.casefold() + "/"):
        destination_text = destination_text[len(primary_name) + 1:]
    destination_relative = Path(destination_text)
    try:
        if destination_relative.is_absolute() or destination_relative.drive or ".." in destination_relative.parts:
            raise PolicyError("The destination must be a relative folder inside the primary approved workspace.")
        destination = policy.resolve_path(str(destination_relative), 0)
        if destination == policy.approved_root:
            raise PolicyError("Choose a destination subfolder inside the workspace.")
        if destination.exists() and not destination.is_dir():
            raise PolicyError("The destination exists but is not a directory.")
        if not destination.exists() and destination.parent != policy.approved_root and not destination.parent.is_dir():
            raise PolicyError("Only one new destination folder level can be created at a time.")
    except (OSError, RuntimeError, ValueError) as exc:
        return _report(goal, "denied", observations, f"Destination folder rejected: {exc}")

    filenames = [source.name.casefold() for source, _ in selected]
    if len(filenames) != len(set(filenames)):
        return _report(goal, "clarification_required", observations, "Matching files share a filename, so copying all of them would collide. Search a narrower source folder or resolve the duplicates first.")
    if destination.is_dir():
        existing_targets = [destination / source.name for source, _ in selected if (destination / source.name).exists()]
        if existing_targets:
            return _report(goal, "denied", observations, f"Copy would overwrite an existing destination ({existing_targets[0]}). No files were copied.")

    planned_actions: list[dict[str, str]] = []
    if selected and not destination.exists():
        planned_actions.append({"action": "create_directory", "path": str(destination)})
    for source, _ in selected:
        planned_actions.append({"action": "copy_file", "source": str(source), "destination": str(destination / source.name)})
    if not approved and planned_actions:
        report = _report(goal, "approval_required", observations, "The matching files are ready to copy. Review the planned changes, then rerun with --approve.")
        report["approved_roots"] = [str(root) for root in policy.approved_roots]
        report["planned_actions"] = planned_actions
        report["plan"] = {
            "step_id": "react-mutation",
            "description": f"Create the destination if needed and copy {len(selected)} matching file(s).",
            "tool_name": "copy_file",
            "arguments": {"destination_folder": str(destination), "file_count": len(selected)},
            "risk_level": "medium",
            "requires_approval": True,
        }
        return report

    return apply_copies(goal, policy, registry, planned_actions, observations)


def apply_copies(goal: str, policy: PathPolicy, registry: ToolRegistry,
                 actions: list[dict[str, str]], observations: list[dict[str, Any]]) -> dict[str, Any]:
    """Execute only reviewed destinations and verified source identities."""
    sources = {entry["path"]: entry for entry in observations if entry["action"] == "read_file_contents"}
    steps = []
    try:
        for action in actions:
            if action["action"] == "create_directory":
                folder = str(Path(action["path"]).relative_to(policy.approved_root))
                policy.resolve_new_path(folder)
                steps.append(tool_step("create_directory", {"path": folder}))
                continue
            entry = sources[action["source"]]
            args = entry["plan"]["arguments"]
            source = policy.resolve_path(args["path"], args["root_index"])
            target = str(Path(action["destination"]).relative_to(policy.approved_root))
            if str(source) != action["source"] or policy.resolve_path(target).exists():
                raise PolicyError("A reviewed path changed or a destination already exists.")
            if not source.is_file() or _digest(source) != entry["tool_result"]["output"]["sha256"]:
                raise PolicyError(f"{source.name} changed since inspection. Please run the search again.")
            steps.append(tool_step("copy_file", {"source_path": args["path"],
                         "source_root_index": args["root_index"], "destination_path": target}))
    except (OSError, ValueError, KeyError) as exc:
        return _report(goal, "denied", observations, f"Copy preflight failed. {exc}")

    log = list(observations)
    for i, (step, action) in enumerate(zip(steps, actions)):
        result = execute_steps(goal, policy, registry, [step], "react_bounded", resolved=True, approved=True)
        log.append({**action, **result})
        if result["status"] != "completed":
            return _report(goal, "partially_completed" if i else "failed", log,
                           "A file operation failed verification. Stopped the workflow.")
    count = sum(step.tool_name == "copy_file" for step in steps)
    return _report(goal, "completed", log, f"Inspected {len(sources)} file(s) and copied {count} matching file(s).")


def _digest(source: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _report(goal: str, status: str, observations: list[dict[str, Any]], summary: str) -> dict[str, Any]:
    return {
        "status": status,
        "goal": goal,
        "planner": "react_bounded",
        "workflow": "react_file_filter_copy",
        "summary": summary,
        "observations": observations,
    }
