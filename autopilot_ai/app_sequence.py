"""One approval at a time for a bounded, locally ordered desktop task."""

import re

from . import app_windows, task_control
from .agent import execute_steps, tool_step
from .ai import credentials, tasks
from .connectors import manager, windows
from .contracts import PlanStep
from .intent import AppRequest


def progress(state, status):
    rows = []
    for index, action in enumerate(state["actions"]):
        label = "Open" if action == "launch" else action.capitalize()
        title = f"{label} {state['app'].capitalize()}"
        if action == "write":
            title = "Write in the blank Notepad tab and leave it unsaved"
        if index < state["index"]:
            phase = "completed"
        elif index == state["index"]:
            phase = status
        else:
            phase = "pending" if status in {"running", "waiting"} else "skipped"
        rows.append({"title": title, "status": phase, "requires_approval": True})
    return rows


def _failure(state, reason, *, retry=False, status="failed"):
    report = {"goal": state["goal"], "planner": "app_task", "status": status,
              "message": reason, "progress": progress(state, "failed")}
    if "MCP connections" in reason:
        report["connection"] = "windows"
        # A later permission can block the entire chain before launch.
        for index in range(state["index"], len(state["actions"])):
            if state["actions"][index] in tasks._WINDOW:
                report["progress"][index]["status"] = "failed"
                break
            report["progress"][index]["status"] = "skipped"
    if retry and state["ref"] and state["actions"][state["index"]] != "launch":
        report["_retry_sequence"] = state
        report["message"] += " Type retry to recheck this window and review the remaining steps."
    return report


def _step(action, app, window=None):
    if action == "launch":
        return tool_step("launch_app", {"app_name": app, "arguments": []}, f"Open {app}.")
    if action not in tasks._WINDOW:
        raise ValueError("This window action is unsupported.")
    args = {"title": app, "action": action}
    if window:
        args.update({k: window[k] for k in ("pid", "title", "handle")})
    return tool_step("mcp_windows_state", args, f"{action.capitalize()} {app}.")


def _preflight(state, policy, registry):
    if state["roots"] != [str(root) for root in policy.approved_roots]:
        raise ValueError("The approved folders changed. Request a new preview.")
    for action in state["actions"][state["index"]:]:
        if action == "write":
            # Insertion has a dedicated preview and verifier, never a generic typing tool.
            if state["app"] != "notepad":
                raise ValueError("I can only insert drafts in a blank Notepad tab.")
            continue
        step = _step(action, state["app"])
        if step.tool_name not in registry.names:
            raise ValueError("A required tool isn't registered.")
        registry.validate_arguments(step.tool_name, step.arguments)
        if step.tool_name == "mcp_windows_state":
            manager.manager.check_permission(step.tool_name)
            windows.available()


def start(request, policy, registry):
    actions = request.actions
    if (request.question or request.app not in tasks.APPS or not 2 <= len(actions) <= 6
            or "launch" in actions[1:] or "write" in actions[:-1]):
        return {"goal": request.goal, "status": "clarification_required",
                "question": request.question or "Which app should I use for these steps?"}
    state = dict(goal=request.goal, app=request.app, actions=actions, index=0, ref=request.previous,
                 roots=[str(root) for root in policy.approved_roots], target=None, content="")
    try:
        _preflight(state, policy, registry)
    except app_windows.WINDOW_ERRORS as exc:
        return _failure(state, str(exc), status="denied")
    if "write" in actions:
        draft = request.draft
        literal = re.fullmatch(r'(?:type|write|put|insert|add)(?: the text| text)? "(.+)"(?: (?:in|into) (?:it|notepad))?', draft, re.I | re.S)
        content = literal[1] if literal else tasks.multiplication(draft)
        if not content and not re.search(r'\b(?:tables?|multiplication)\b|"', draft, re.I):
            proposal = tasks.plan(AppRequest(draft, "notepad", "write"))
            content = proposal[1] if proposal else None
        if content:
            content = content.replace("\r\n", "\n")
        if not app_windows.valid_content(content) or credentials.looks_like_key(content):
            return {"goal": request.goal, "status": "clarification_required",
                    "question": 'What should I write? Quote plain text, specify a table range like 1 to 10, or connect an AI provider for a draft.'}
        state["content"] = content
    return review(state, policy, registry)


def _check_target(state):
    ref = state["ref"]
    if not ref:
        raise ValueError("Which window should I use? Open the app in this chat first.")
    if state["content"]:
        target = app_windows._target(ref)
        if ((state.get("new_tab") and state["new_tab"] != target.get("tab"))
                or (state["target"] and state["target"] != target)):
            raise ValueError("The Notepad tab changed. Request a fresh preview.")
        if state.get("window_action") and not windows.matches_state(
                app_windows.remembered_window(ref), {"action": state["window_action"]}):
            raise ValueError("The reviewed window state changed. Restore its previous state before continuing.")
        state["target"] = target
        state["ref"] = dict(ref, handle=target["handle"])
        return target
    window = app_windows.remembered_window(ref)
    if state["target"] and window["title"] != state["target"]["title"]:
        raise ValueError("The reviewed window changed. Request a fresh preview.")
    state["target"] = window
    state["ref"] = dict(ref, handle=window["handle"])
    return window


def review(state, policy, registry, *, retry=False):
    """Bind the next operation to observed evidence before showing its exact preview."""
    state = state.copy()
    task_control.checkpoint()
    action = state["actions"][state["index"]]
    try:
        _preflight(state, policy, registry)
        if action != "launch" and not state["ref"]:
            if retry or state["index"]:
                raise ValueError("I couldn't verify the newly opened window. No further steps ran.")
            if state["content"]:
                target = app_windows._target(None)
            else:
                args = {"title": state["app"], "action": action, "pid": 0, "handle": 0}
                target = windows.bind_window(args)
            path, created = app_windows._identity(target["pid"])
            if not state["content"] and not app_windows.matches_application(state["app"], path):
                raise ValueError("Which window do you mean? Open the app in this chat first.")
            state["ref"] = {"name": state["app"], "pid": target["pid"], "handle": target["handle"],
                            "created": created}
        window = _check_target(state) if action != "launch" else None
        if action == "write":
            report = app_windows.preview(state["goal"], state["roots"], state["content"], state["ref"])
            if report.get("plan", {}).get("arguments") != {**window, "content": state["content"]}:
                raise ValueError("The blank Notepad tab changed. Request a fresh preview.")
        else:
            step = _step(action, state["app"], window)
            if retry and action != "launch":
                current = app_windows.remembered_window(state["ref"])
                if windows.matches_state(current, step.arguments):
                    return _next(state, policy, registry, {"status": "completed", "goal": state["goal"],
                        "message": "Windows confirmed the requested state. No action was repeated."})
            report = execute_steps(state["goal"], policy, registry, [step], "app_task", inspection_only=True)
    except app_windows.WINDOW_ERRORS as exc:
        if not state["index"] and not retry:
            return {"goal": state["goal"], "status": "clarification_required", "question": str(exc)}
        return _failure(state, str(exc), retry=bool(state["target"]) and not retry)
    if report["status"] != "approval_required":
        return _failure(state, report.get("message") or report.get("question") or "Couldn't prepare this step.")
    report.update(_sequence=state, progress=progress(state, "waiting"))
    return report


def _next(state, policy, registry, result):
    action = state["actions"][state["index"]]
    if action in {"maximize", "minimize", "restore"}:
        state = dict(state, window_action=action)
    elif action == "focus":
        state = dict(state, window_action=None)
    state = dict(state, index=state["index"] + 1)
    if state["index"] == len(state["actions"]):
        return dict(result, progress=progress(state, "completed"))
    if (control := task_control.current.get()) and control.stop.is_set():
        report = {"status": "cancelled", "goal": state["goal"], "planner": "app_task",
                  "progress": progress(state, "skipped"), "message": "Stopped before the next step."}
    else:
        report = review(state, policy, registry)
    if result.get("verification"):
        report["steps"] = [result]
    return report


def advance(preview, policy, registry, remember_app=False):
    """Consume exactly one server-held decision. Never retry a launch or insertion."""
    state = preview["_sequence"].copy()
    preview["status"] = "consumed"
    action = state["actions"][state["index"]]
    step = PlanStep.model_validate(preview["plan"])
    if remember_app:
        return _failure(state, "Each step requires a separate decision.", status="denied")
    try:
        task_control.checkpoint()
        _preflight(state, policy, registry)
        window = _check_target(state) if action != "launch" else None
        if action == "write":
            if step.tool_name != "notepad_insert" or step.arguments != {**window, "content": state["content"]}:
                raise ValueError("The insertion preview changed.")
            task_control.checkpoint()
            result = app_windows.resume(preview, step)
        else:
            expected = _step(action, state["app"], window)
            if (step.tool_name != expected.tool_name or
                    step.arguments != registry.validate_arguments(expected.tool_name, expected.arguments)):
                raise ValueError("The reviewed operation changed.")
            result = execute_steps(state["goal"], policy, registry, [step], "app_task",
                                   approved=True, resolved=True, inspection_only=True)
    except app_windows.WINDOW_ERRORS as exc:
        return _failure(state, str(exc), retry=True)
    if result["status"] != "completed" or not result.get("verification", {}).get("passed"):
        failure = _failure(state, result.get("message") or "Couldn't verify this step.", retry=action != "write")
        return {**result, **failure}
    if action == "launch":
        output = result["tool_result"]["output"]
        ref = app_windows.launched(output)
        if ref and not output.get("window_ref") and ref["pid"] != output["pid"]:
            ref = None
        state = dict(state, ref=ref, new_tab=output.get("new_tab"))
    return _next(state, policy, registry, result)
