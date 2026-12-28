"""Resume a trusted, server-held preview. Never accept plans from the UI."""

from pathlib import Path
from typing import Any

from .agent import execute_steps, file_version
from . import app_windows
from .approved_apps import ApprovedAppError, approve_app
from .contracts import PlanStep
from .policy import PathPolicy
from .tools import ToolRegistry


def resume_preview(preview: dict[str, Any], workspace: Path, approved_dirs: list[Path],
                   *, remember_app: bool = False) -> dict[str, Any]:
    goal = preview["goal"]
    policy = PathPolicy(workspace, approved_dirs)
    registry = ToolRegistry(policy)
    if "_sequence" in preview and preview.get("status") == "approval_required":
        from .app_sequence import advance
        return advance(preview, policy, registry, remember_app)
    if (preview.get("status") != "approval_required"
            or preview.get("approved_roots") != [str(root) for root in policy.approved_roots]):
        return {"goal": goal, "status": "denied",
                "message": "The approved folders changed. Request a new preview."}
    if preview.get("office_destination"):
        from .office_save import finish_save
        return finish_save(preview, policy)
    if preview.get("workflow") == "react_file_filter_copy":
        from .react import apply_copies
        return apply_copies(goal, policy, registry, preview["planned_actions"], preview["observations"])

    step = PlanStep.model_validate(preview["plan"])
    planner = preview["planner"]
    if remember_app and (step.tool_name != "launch_app" or step.arguments.get("arguments")
                         or planner in {"langgraph_react", "app_task"}):
        return {"goal": goal, "status": "denied",
                "message": "Only a direct application launch without arguments can be remembered."}
    if planner == "app_task" and step.tool_name == "notepad_insert":
        return app_windows.resume(preview, step)
    if "file_version" in preview:
        arguments = step.arguments
        if step.tool_name == "copy_file":
            path = policy.resolve_path(arguments["source_path"], arguments["source_root_index"])
        else:
            path = policy.resolve_path(arguments["path"], arguments["root_index"])
        if (str(path) != (preview.get("resolved_source") or preview["resolved_path"])
                or file_version(path) != preview["file_version"]):
            return {"goal": goal, "status": "denied",
                    "message": "The file changed since review. Request a fresh preview."}
    result = execute_steps(goal, policy, registry, [step], planner, resolved=True,
                           approved=True, inspection_only=planner == "langgraph_react")
    if result["status"] != "completed":
        return result
    if planner == "app_task" and step.tool_name == "launch_app" and "notepad_draft" in preview:
        return app_windows.after_launch(result, preview["notepad_draft"])
    if remember_app:
        try:
            approve_app(step.arguments["app_name"])
            result["message"] = "Application launched and saved for future direct launches."
        except ApprovedAppError as exc:
            result["message"] = f"Application launched. Could not save permission. {exc}"

    remaining = preview.get("remaining_steps", [])
    if remaining:
        # This approval covers exactly one action. Later changes need new previews.
        tail = execute_steps(goal, policy, registry, [PlanStep.model_validate(s) for s in remaining], planner)
        if tail["status"] == "approval_required":
            tail["steps"] = [result, *tail.get("steps", [])]
            return tail
        return {
            "goal": goal, "planner": planner, "approved_roots": preview["approved_roots"],
            "status": "completed" if tail["status"] == "completed" else "partially_completed",
            "steps": [result, *tail.get("steps", [tail])],
            "message": tail.get("question") or tail.get("message") or "Verified the requested steps.",
        }
    if planner == "langgraph_react":
        from .langgraph_agent.runner import _missing_evidence
        previous = preview.get("steps", [])
        if (any(not s.get("verification", {}).get("passed") for s in previous)
                or _missing_evidence(goal, [*previous, result])):
            result.update(status="partially_completed",
                          message="Verified the approved action. Other requested work remains unconfirmed.")
        else:
            result["message"] = result["verification"]["summary"]
    return result
