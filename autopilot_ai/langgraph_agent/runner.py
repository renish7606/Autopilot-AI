"""Public entry point for LangGraph ReAct mode."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from autopilot_ai.approved_dirs import load_approved_dirs
from autopilot_ai.agent import APPROVAL_TOOLS, search_and_read
from autopilot_ai.policy import PathPolicy
from autopilot_ai.tools import ToolRegistry


def _tool_payload(message: Any) -> dict[str, Any]:
    content = message.content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            return parsed if isinstance(parsed, dict) else {"status": "error", "message": "Tool returned malformed output."}
        except json.JSONDecodeError:
            return {"status": "error", "message": content[:2000]}
    return {"status": "error", "message": "Tool returned output in an unsupported format."}


def _missing_evidence(goal: str, steps: list[dict[str, Any]]) -> bool:
    """A verified search alone cannot justify a read, write or launch claim."""
    performed = {item["plan"]["tool_name"] for item in steps}
    required = (
        (r"\b(?:find|locate|search)\b", {"search_files", "search_web", "semantic_search", "mcp_browser_links", "mcp_git_log"}),
        (r"\b(?:inspect|show) (?:the )?(?:active window|desktop|screen)\b", {"inspect_active_window"}),
        (r"\b(?:copy|duplicate)\b", {"copy_file"}),
        (r"\b(?:write|save|append|overwrite)\b", {"write_file"}),
        (r"\b(?:make|create)\b.{0,20}\b(?:folder|directory)\b", {"create_directory"}),
        (r"\bcreate\b.{0,20}\bfile\b", {"write_file"}),
        (r"\b(?:read|summari[sz]e)\b", {"read_file_contents", "open_webpage", "semantic_search", "mcp_browser_snapshot", "mcp_browser_links", "mcp_git_status", "mcp_git_diff", "mcp_git_log", "mcp_office_read", "mcp_windows_inspect"}),
        (r"\b(?:open|launch|start)\b", {"open_webpage", "launch_app", "open_pdf", "read_file_contents", "mcp_office_read", "mcp_windows_list"}),
        (r"\b(?:click|type|press)\b", {"desktop_action"}),
        (r"\b(?:run|execute)\b", {"run_command"}),
    )
    return any(re.search(pattern, goal, re.I) and not tools.intersection(performed) for pattern, tools in required)


def run_langgraph_goal(
    goal: str,
    workspace: Path,
    model_name: str | None = None, *, policy: PathPolicy | None = None,
) -> dict[str, Any]:
    """Run a model task. Approvals are resumed outside the model loop."""
    if policy is None:
        policy = PathPolicy(workspace, load_approved_dirs())
        direct = search_and_read(goal, policy, ToolRegistry(policy))
        if direct is not None:
            return direct

    try:
        from .graph import MAX_ITERATIONS, build_graph
        from langchain_core.messages import HumanMessage, ToolMessage
    except ImportError as exc:
        return {
            "status": "error",
            "goal": goal,
            "message": f"LangGraph dependencies are unavailable: {exc}. Install requirements.txt.",
        }

    resolved_model = model_name or os.environ.get("AUTOPILOT_MODEL", "qwen2.5:0.5b")
    try:
        graph = build_graph(str(workspace), resolved_model, policy=policy, goal=goal)
    except Exception as exc:
        return {"status": "error", "goal": goal, "planner": "langgraph_react", "message": f"Could not build LangGraph: {exc}"}

    initial_state = {
        "messages": [HumanMessage(content=goal)],
        "goal": goal,
        "workspace": str(workspace),
        "iterations": 0,
        "final_answer": None,
        "stalled": False,
    }
    try:
        final_state = graph.invoke(initial_state)
    except Exception as exc:
        if isinstance(exc, ConnectionError) or re.search(r"10061|connection refused|actively refused|failed to connect", str(exc), re.I):
            from ..questions import MODEL_HELP
            return {"status": "error", "goal": goal, "planner": "langgraph_react", "message": MODEL_HELP}
        return {"status": "error", "goal": goal, "planner": "langgraph_react", "message": f"LangGraph execution failed: {exc}"}

    messages = final_state.get("messages", [])
    tool_messages = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolMessage) and getattr(message, "tool_call_id", None)
    }
    steps: list[dict[str, Any]] = []
    approvals: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for message in messages:
        for call in getattr(message, "tool_calls", []) or []:
            name = call.get("name", "unknown")
            arguments = call.get("args", {})
            if name == "finish":
                continue
            tool_message = tool_messages.get(call.get("id"))
            payload = _tool_payload(tool_message) if tool_message else {
                "status": "error", "message": "The tool call did not produce an observation."
            }
            arguments = payload.get("arguments", arguments)
            plan = {
                "tool_name": name,
                "description": f"LangGraph selected {name}.",
                "arguments": arguments if isinstance(arguments, dict) else {},
                "risk_level": "medium" if name in APPROVAL_TOOLS else "low",
                "requires_approval": name in APPROVAL_TOOLS,
            }
            if payload.get("requires_approval") is True:
                approvals.append(payload)
                continue

            tool_result = payload.get("tool_result")
            verification = payload.get("verification")
            if not isinstance(tool_result, dict):
                tool_result = {
                    "status": "denied" if payload.get("status") == "denied" else "error",
                    "output": {"detail": payload.get("message", "Tool did not return a result.")},
                    "error_code": "approval_or_execution_error",
                }
            if not isinstance(verification, dict):
                verification = {
                    "passed": False,
                    "summary": payload.get("message", "Operation was not executed or verified."),
                    "evidence": {},
                }
            step = {
                "plan": plan,
                "tool_result": tool_result,
                "verification": verification,
                "attempts": payload.get("attempts", 1),
            }
            steps.append(step)
            if tool_result.get("status") != "success" or verification.get("passed") is not True:
                failures.append(step)

    iterations = final_state.get("iterations", 0)
    final_answer = final_state.get("final_answer")
    last_message = messages[-1] if messages else None
    if not isinstance(final_answer, str) or not final_answer.strip():
        content = getattr(last_message, "content", "") if last_message else ""
        final_answer = content if isinstance(content, str) else ""

    verified_count = sum(
        step["tool_result"].get("status") == "success" and step["verification"].get("passed") is True
        for step in steps
    )
    if approvals:
        status = "approval_required"
        message = "Review the exact operation before approving it."
    elif final_state.get("stalled"):
        status = "partially_completed" if verified_count else "failed"
        message = "Stopped before repeating the same action. Try a more specific request."
    elif iterations >= MAX_ITERATIONS and not final_state.get("final_answer"):
        status = "partially_completed"
        message = f"Reached the maximum of {MAX_ITERATIONS} planning iterations before receiving a final answer."
    elif failures:
        status = "partially_completed" if verified_count else "failed"
        message = "One or more tool operations failed or could not be independently verified."
    elif not verified_count:
        status = "failed"
        message = "The model provided no verified tool result. No action was confirmed."
    elif _missing_evidence(goal, steps):
        status = "partially_completed"
        message = "Some steps were verified, but the requested operation is still unconfirmed."
    elif final_answer.strip():
        status = "completed"
        message = final_answer.strip()
    else:
        status = "failed"
        message = "LangGraph did not return a final answer."

    report: dict[str, Any] = {
        "status": status,
        "goal": goal,
        "planner": "langgraph_react",
        "approved_roots": [str(root) for root in policy.approved_roots],
        "message": message,
        "iterations": iterations,
        "steps": steps,
    }
    if approvals:
        report["plan"] = approvals[0]["plan"]
        for key in ("resolved_path", "resolved_source", "file_version"):
            if key in approvals[0]:
                report[key] = approvals[0][key]
    return report
