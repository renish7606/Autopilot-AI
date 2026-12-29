"""Shared task entry point and validated step executor for every planner."""

from pathlib import Path
from dataclasses import replace
import re
import time
from typing import Any

from .approved_apps import ApprovedAppError, is_app_approved
from .contracts import PlanStep
from .connectors import manager as mcp_runtime
from .connectors.catalog import CLOUD, TOOLS as MCP_TOOLS, direct_step
from .connectors.verification import verify_mcp
from .connectors.windows import WindowChoices
from .scopes import AmbiguousReadFile, AmbiguousSearchScope, _resolve_read_scope, _resolve_search_scope
from .routing import route_request
from .intent import AppRequest, FolderChoice, ResumeSequence, TaskRequest, WordDraft, discover, informal_command
from .intent import OpenPdfSummary, open_pdf_summary, book_summary
from .intent import approved_folders_request, workspace_listing, office_save_request
from .ai import tasks
from . import app_windows
from . import market, questions
from . import task_control
from .session_state import candidate_index
from .planner import ClarificationRequired, ModelPlannerError, PlanningError, plan_goal_steps, plan_with_ollama, plan_with_ollama_steps
from .policy import PathPolicy, PolicyError, command_risk
from .recovery import MAX_ATTEMPTS, should_retry
from .tools import ToolArgumentsError, ToolRegistry, normalize_command
from .verifier import (
    verify_app_launch, verify_command_execution, verify_copied_file, verify_created_directory,
    verify_directory_listing, verify_file_contents, verify_file_search, verify_webpage_open,
    verify_web_search, verify_desktop_action, verify_desktop_inspection, verify_written_file,
    verify_pdf_open, verify_semantic_search,
)


def run_goal(
    goal: TaskRequest,
    workspace: Path,
    planner: str = "auto",
    approved_dirs: tuple[Path, ...] | list[Path] = (),
    approved: bool = False,
    desktop_delay_seconds: int = 0,
) -> dict[str, Any]:
    request = goal
    goal = request if isinstance(request, str) else request.goal
    try:
        policy = PathPolicy(workspace, approved_dirs)
    except (PolicyError, OSError, ValueError) as exc:
        return {"status": "denied", "goal": goal, "message": f"Approved directory rejected: {exc}"}
    registry = ToolRegistry(policy)

    if planner not in {"auto", "heuristic", "ollama", "langgraph"}:
        return {"status": "error", "goal": goal, "message": f"Unknown planner: {planner}"}
    if not isinstance(desktop_delay_seconds, int) or isinstance(desktop_delay_seconds, bool) or not 0 <= desktop_delay_seconds <= 30:
        return {"status": "error", "goal": goal, "message": "Desktop delay must be an integer from 0 to 30 seconds."}
    if isinstance(request, WordDraft):
        from .workflows import preview_word
        return preview_word(request, policy, registry)
    auto = planner == "auto" and not desktop_delay_seconds
    if isinstance(request, ResumeSequence):
        from .app_sequence import review
        return review(request.state, policy, registry, retry=True)
    if not desktop_delay_seconds:
        chain = request if isinstance(request, AppRequest) else tasks.sequence(goal) if isinstance(request, str) else None
        if chain and chain.operation == "sequence":
            from .app_sequence import start
            return start(chain, policy, registry)
    if isinstance(request, str) and not desktop_delay_seconds:
        if approved_folders_request(goal):
            return {"goal": goal, "status": "completed",
                    "message": "Approved dirs: " + ", ".join(map(str, policy.approved_roots))}
        if planner in {"auto", "heuristic"} and workspace_listing(goal):
            listing = tool_step("list_directory", {"path": "."}, "List entries in the approved workspace.")
            return execute_steps(goal, policy, registry, [listing], "heuristic")
        if save := office_save_request(goal):
            from .office_save import preview_save
            return preview_save(goal, policy, *save)
    if auto:
        pdf = request if isinstance(request, OpenPdfSummary) else open_pdf_summary(goal)
        if pdf:
            from .workflows import summarize_open_pdf
            return summarize_open_pdf(pdf, policy, registry)
        if book_summary(goal):
            return questions.general_answer(goal, book=True)
        application = request if isinstance(request, AppRequest) else tasks.recognize(goal)
        if application:
            return _application_task(application, policy, registry)
    if (auto or isinstance(request, FolderChoice)) and (discovery := discover(goal)):
        from .workflows import run_discovery
        if isinstance(request, FolderChoice):
            discovery = replace(discovery, folder=request.folder)
        return run_discovery(goal, discovery, policy, registry)
    normalized = informal_command(goal) if auto else goal
    result = _dispatch(normalized, workspace, policy, registry, planner, approved, desktop_delay_seconds)
    if normalized != goal:
        result["goal"] = goal
    return result


def _application_task(request, policy, registry):
    goal = request.goal
    proposal = tasks.plan(request)
    if not proposal:
        if not request.app:
            question = "Which application do you mean? Open it in this chat or mention it by name."
        elif request.operation == "unsupported":
            question = "Which action should I take? I can open an app, adjust a window or insert text into a blank Notepad tab. I can't save or close it in this workflow."
        elif request.app != "notepad":
            question = "I couldn't confirm the action. Try asking to open, focus, minimize, maximize or restore the app."
        else:
            question = ("I couldn't confirm a Notepad action. Try “Make tables from 1 to 10 in Notepad”. "
                        "For a custom draft, use a connected Gemini or OpenAI model.")
        return {"goal": goal, "status": "clarification_required", "question": question}
    action, content = proposal

    def launch():
        step = tool_step("launch_app", {"app_name": request.app, "arguments": []}, f"Open {request.app}.")
        # Inferred launches always need a fresh decision, even for previously approved apps.
        return execute_steps(goal, policy, registry, [step], "app_task", inspection_only=True)

    if action == "launch":
        return launch()
    if request.operation == "launch_write":
        return app_windows.after_launch(launch(), content)
    if action in {"draft", "tables"}:
        return app_windows.preview(goal, [str(root) for root in policy.approved_roots], content, request.previous,
                                   offer_launch=launch if request.previous is None else None)
    arguments = {"title": request.app, "action": action}
    if request.previous:
        try:
            window = app_windows.remembered_window(request.previous)
        except app_windows.WINDOW_ERRORS as exc:
            return {"goal": goal, "status": "clarification_required", "question": str(exc)}
        arguments.update({key: window[key] for key in ("title", "pid", "handle")})
    step = tool_step("mcp_windows_state", arguments, f"{action.capitalize()} {request.app}.")
    return execute_steps(goal, policy, registry, [step], "app_task")


def _dispatch(goal, workspace, policy, registry, planner, approved, desktop_delay_seconds):
    from .react import parse_file_workflow, run_file_workflow

    mcp_step = direct_step(goal)
    if mcp_step:
        report = execute_steps(goal, policy, registry, [mcp_step], "mcp", approved=approved,
                               desktop_delay_seconds=desktop_delay_seconds)
        if mcp_step.tool_name in {"mcp_gmail_read", "mcp_drive_read"} and report["status"] == "completed":
            from .connectors.cloud import answer_from_cloud
            answer_from_cloud(goal, report)
        return report
    # Selected paths and retries are literal file operations, even in model mode.
    literal_file = re.fullmatch(r'(read|open) "([^"\r\n]+)"', goal.strip(), re.I)
    if literal_file and (literal_file[1].lower() == "read" or Path(literal_file[2]).is_absolute()):
        open_pdf = literal_file[1].lower() == "open" and Path(literal_file[2]).suffix.casefold() == ".pdf"
        step = tool_step("open_pdf" if open_pdf else "read_file_contents", {"path": literal_file[2]})
        return execute_steps(goal, policy, registry, [step], "heuristic", approved=approved,
                             desktop_delay_seconds=desktop_delay_seconds)
    if not desktop_delay_seconds:
        def search_price(query):
            step = tool_step("search_web", {"query": query, "max_results": 5})
            return execute_steps(goal, policy, registry, [step], "heuristic")

        if quote := market.quote(goal, search_price):
            return quote
        try:
            pdf = questions.pdf_question(goal)
            document = (pdf, True) if pdf else questions.named_document(goal, policy)
        except (OSError, ValueError, RuntimeError) as exc:
            return {"status": "denied", "goal": goal, "message": str(exc)}
        if document:
            target, summarize = document
            step = direct_step(f'read "{target}"') or tool_step("read_file_contents", {"path": target})
            report = execute_steps(goal, policy, registry, [step], "heuristic")
            if summarize:
                if report["status"] == "completed":
                    from .conversation import _answer_from_read
                    _answer_from_read(goal, "question" if pdf else "summarize", report)
                elif report["status"] == "clarification_required":
                    report["requested_tool"] = "summarize"
            return report
        if web := questions.web_question(goal):
            tool, arguments, question = web
            report = execute_steps(goal, policy, registry, [tool_step(tool, arguments)], "heuristic")
            questions.answer_web(report, question)
            if (planner == "auto" and tool == "open_webpage" and report["status"] in {"failed", "partially_completed"}
                    and (query := questions.score_fallback(arguments["url"], question))):
                fallback = execute_steps(goal, policy, registry, [tool_step("search_web", {"query": query})], "heuristic")
                questions.answer_web(fallback, query)
                return {"goal": goal, "planner": "heuristic", "steps": [report, fallback],
                        "status": fallback["status"], "approved_roots": report["approved_roots"],
                        "message": "The page didn't confirm the score. I tried public search.\n" + fallback.get("message", "")}
            return report
        if shopping := questions.shopping_search(goal):
            report = execute_steps(goal, policy, registry, [tool_step("search_web", shopping[0])], "heuristic")
            if report["status"] == "completed":
                preview = questions.compare_products(report, *shopping[1:])
                if preview:
                    result = execute_steps(goal, policy, registry, [preview], "heuristic", approved=approved)
                    if result["status"] == "approval_required":
                        result["steps"] = [report]
                        result["message"] = report["message"] + " Review the proposed spreadsheet before saving."
                    elif result["status"] != "completed":
                        report.update(status="partially_completed", message=report["message"] + " " + result["message"])
                        return report
                    return result
            return report
    if parse_file_workflow(goal) is not None:
        if desktop_delay_seconds:
            return {"status": "error", "goal": goal, "message": "--delay-seconds can only be used with desktop inspection."}
        return run_file_workflow(goal, policy, registry, approved)
    if planner != "ollama" and not desktop_delay_seconds:
        direct = search_and_read(goal, policy, registry)
        if direct is not None:
            return direct
    if planner in {"auto", "langgraph"} and not desktop_delay_seconds:
        route, response = route_request(goal)
        if response is not None:
            return response
        if planner == "auto" and questions.is_question(goal):
            return questions.general_answer(goal)
        if planner == "langgraph" or route == "langgraph":
            from .langgraph_agent.runner import run_langgraph_goal
            return run_langgraph_goal(goal, workspace, policy=policy)
    planner_used = "heuristic" if planner == "auto" else planner
    planner_note = None
    try:
        steps = plan_goal_steps(goal)
    except ClarificationRequired as exc:
        return {"status": "clarification_required", "goal": goal, "question": exc.question}
    except PlanningError as exc:
        return {"status": "unsupported", "goal": goal, "message": str(exc)}

    if planner == "ollama":
        # Explicit model mode is still bounded by the deterministic intent.
        # Do not repeat parsing or accept permission metadata from the model.
        try:
            proposed = ([plan_with_ollama(goal, registry.native_names)] if len(steps) == 1
                        else plan_with_ollama_steps(goal, registry.native_names))
            if len(steps) != len(proposed) or not all(
                _matches_intent(candidate, expected, registry) for candidate, expected in zip(proposed, steps)
            ):
                raise ModelPlannerError("Model actions differed from the validated request.")
            steps = proposed
        except (PlanningError, ModelPlannerError) as exc:
            planner_used = "heuristic_fallback"
            planner_note = f"Used the deterministic plan. {exc}"

    return execute_steps(goal, policy, registry, steps, planner_used, approved=approved,
                         desktop_delay_seconds=desktop_delay_seconds, planner_note=planner_note)


def search_and_read(goal: str, policy: PathPolicy, registry: ToolRegistry) -> dict[str, Any] | None:
    """Resolve an explicit ordinal against a freshly verified local search."""
    match = re.fullmatch(
        r"((?:please\s+)?(?:find|search|locate|look for)\s+.+?)\s+(?:and(?: then)?|then)\s+read\s+(.+)",
        goal.strip(), re.I,
    )
    if not match:
        return None
    position = candidate_index(match[2])
    if position is None:
        return None
    try:
        plan = plan_goal_steps(match[1])
    except PlanningError:
        return None
    if len(plan) != 1 or plan[0].tool_name not in {"search_files", "semantic_search"}:
        return None
    found = execute_steps(goal, policy, registry, plan, "heuristic")
    if found["status"] != "completed":
        return found
    output = found["tool_result"]["output"]
    hits = (output["matches"] if plan[0].tool_name == "search_files"
            else [row["file_path"] for row in output["results"]])
    if not hits:
        return {**found, "status": "partially_completed", "message": output.get("note") or "No matching files to read."}
    if not 1 <= position <= len(hits):
        return {"status": "clarification_required", "goal": goal, "steps": [found],
                "question": "Which of these matching files should I read?", "candidates": hits,
                "candidate_kind": "read_file", "requested_tool": "read_file_contents"}
    path = hits[position - 1]
    result = read_search_hit(goal, policy, registry, found, path)
    success = result["status"] == "completed"
    return {
        "goal": goal, "planner": "heuristic", "steps": [found, result], "iterations": 0,
        "approved_roots": found["approved_roots"],
        "progress": [
            {"title": "Find matching files", "status": "completed", "requires_approval": False},
            {"title": f"Read {Path(path).name}", "status": "completed" if success else "failed",
             "requires_approval": False},
        ],
        "status": "completed" if success else "partially_completed",
        "message": f"Found and read {Path(path).name}." if success else result.get("message", "Could not verify the read."),
    }


def read_search_hit(goal, policy, registry, found, path):
    """Read only a verified absolute hit. Never search again for a vanished basename."""
    output = found.get("tool_result", {}).get("output", {})
    hits = (output.get("matches", []) if found.get("plan", {}).get("tool_name") == "search_files"
            else [row["file_path"] for row in output.get("results", [])])
    failed = {"status": "failed", "goal": goal,
              "message": "The selected search result changed or could not be verified. Search again."}
    target = Path(path)
    if (found.get("status") != "completed" or not found.get("verification", {}).get("passed")
            or path not in hits or not target.is_absolute()):
        return failed
    try:
        root_index = next(i for i, root in enumerate(policy.approved_roots) if target.is_relative_to(root))
        relative = str(target.relative_to(policy.approved_roots[root_index]))
        if policy.resolve_path(relative, root_index) != target:
            return failed
        version = file_version(target)
        if not version:
            return failed
        read = direct_step(f'read "{path}"')
        if not read or read.tool_name != "mcp_office_read":
            read = tool_step("read_file_contents", {"path": relative, "root_index": root_index},
                             "Read the selected search result.")
        read.step_id = "step-2"
        result = execute_steps(goal, policy, registry, [read], "heuristic", resolved=True)
        if (file_version(target) != version or result["status"] == "completed"
                and Path(result["tool_result"]["output"].get("path", "")) != target):
            return failed
        return result
    except (OSError, ValueError, RuntimeError, StopIteration):
        return failed


APPROVAL_TOOLS = frozenset({
    "write_file", "create_directory", "copy_file", "desktop_action", "open_pdf", "launch_app",
    *(name for name, spec in MCP_TOOLS.items() if spec.approval),
})


def tool_step(name: str, arguments: dict[str, Any], description: str = "") -> PlanStep:
    return PlanStep(step_id="step-1", tool_name=name, arguments=arguments,
                    description=description or name.replace("_", " ").capitalize(),
                    expected_result="Independently verify the tool result.")


def file_version(path: Path) -> list[int] | None:
    """Detect ordinary replacement or modification between preview and decision."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def execute_steps(
    goal: str, policy: PathPolicy, registry: ToolRegistry, steps: list[PlanStep], planner_used: str,
    *, approved: bool = False, resolved: bool = False, desktop_delay_seconds: int = 0,
    planner_note: str | None = None, inspection_only: bool = False,
) -> dict[str, Any]:
    """One policy, execution and verification path for native and model-selected tools.

    Resolved steps already have root-relative arguments; never search again for
    the user's filename when replaying a reviewed step or reading a search hit.
    """
    if not steps:
        return {"status": "failed", "goal": goal, "message": "No executable steps were supplied."}
    step_reports = []
    if desktop_delay_seconds and any(step.tool_name != "inspect_active_window" for step in steps):
        return {"status": "error", "goal": goal, "message": "--delay-seconds can only be used with desktop inspection."}
    for index, step in enumerate(steps):
        task_control.checkpoint()
        if step.tool_name not in registry.names:
            return {"status": "denied", "goal": goal, "message": "Plan selected a tool that is not registered."}
        if not resolved and step.tool_name == "search_files":
            try:
                resolved_scope = _resolve_search_scope(policy, step.arguments)
                step = step.model_copy(update={"arguments": resolved_scope})
            except AmbiguousSearchScope as exc:
                return {
                    "status": "clarification_required",
                    "goal": goal,
                    "question": f"More than one approved folder matches '{exc.folder}'. Specify the full path of the folder to search.",
                    "candidates": [str(candidate) for candidate in exc.candidates],
                    "scope_kind": "folder",
                }
            except (TypeError, ValueError, OSError, RuntimeError) as exc:
                return {"status": "denied", "goal": goal, "message": f"Search folder rejected: {exc}"}
        elif not resolved and step.tool_name in {"read_file_contents", "open_pdf"}:
            try:
                resolved_scope = _resolve_read_scope(policy, step.arguments)
                step = step.model_copy(update={"arguments": resolved_scope})
            except AmbiguousReadFile as exc:
                return {
                    "status": "clarification_required",
                    "goal": goal,
                    "question": (f"I couldn't find '{exc.requested}'. Did you mean one of these files?" if exc.suggestions
                                 else f"More than one approved file matches '{exc.requested}'. Specify its relative path or full path."),
                    "candidates": [str(candidate) for candidate in exc.candidates],
                    "candidate_kind": "read_file", "requested_tool": step.tool_name,
                }
            except (TypeError, ValueError, OSError, RuntimeError) as exc:
                return {"status": "denied", "goal": goal, "message": f"File path rejected: {exc}"}
        try:
            validated_arguments = registry.validate_arguments(step.tool_name, step.arguments)
        except ToolArgumentsError as exc:
            return {
                "status": "denied",
                "goal": goal,
                "message": "The proposed plan contains invalid tool arguments; no operation was executed.",
                "plan": step.model_dump(),
                "argument_errors": exc.detail,
            }
        step = step.model_copy(update={"arguments": validated_arguments})
        if step.tool_name in MCP_TOOLS:
            if MCP_TOOLS[step.tool_name].server in CLOUD:
                requested = direct_step(goal)
                if not requested or (requested.tool_name, requested.arguments) != (step.tool_name, step.arguments):
                    return {"status": "denied", "goal": goal, "message": "Cloud queries require an explicit request."}
            try:
                authorization = mcp_runtime.manager.authorize(policy, step.tool_name, step.arguments)
            except WindowChoices as exc:
                return {"status": "clarification_required", "goal": goal, "question": str(exc),
                        "candidate_kind": "window", "candidates": exc.titles, "action": step.arguments["action"]}
            except (ValueError, OSError, RuntimeError) as exc:
                failure = {"status": "denied", "goal": goal, "message": str(exc)}
                if "MCP connections" in str(exc):
                    failure["connection"] = MCP_TOOLS[step.tool_name].server
                if "Destination already exists" in str(exc):
                    failure["message"] += _suggest_name(Path(step.arguments["path"]), policy.approved_root)
                return failure
        # Derive permission from the validated operation, never model-supplied flags.
        requires_approval = step.tool_name in APPROVAL_TOOLS
        risk_level = "medium" if requires_approval else "low"
        if step.tool_name == "run_command":
            try:
                step.arguments["command"] = normalize_command(step.arguments["command"])
                risk_level, requires_approval = command_risk(step.arguments["command"])
            except PolicyError as exc:
                return {"status": "denied", "goal": goal, "message": f"Command rejected: {exc}"}
            if inspection_only and requires_approval:
                return {"status": "denied", "goal": goal, "message": "Model-selected commands must be safe inspection commands."}
        elif step.tool_name == "launch_app" and not inspection_only and not step.arguments["arguments"]:
            try:
                requires_approval = not is_app_approved(step.arguments["app_name"])
            except ApprovedAppError as exc:
                return {"status": "error", "goal": goal, "message": f"Approved-application policy could not be read: {exc}"}
        step = step.model_copy(update={"risk_level": risk_level, "requires_approval": requires_approval})
        target = source = None
        search_targets = []
        try:
            if step.tool_name in MCP_TOOLS:
                target, source = authorization.target, authorization.source
            elif step.tool_name == "write_file":
                mode = step.arguments["mode"]
                if step.arguments["root_index"] != 0:
                    raise PolicyError("Write files only inside the primary workspace.")
                target = policy.resolve_path(step.arguments["path"])
                if mode == "create_new" and target.exists():
                    return {
                        "status": "clarification_required", "goal": goal,
                        "question": f"{target.name} already exists. Specify whether to append to it or overwrite it, and include the new content."
                                    + _suggest_name(target, policy.approved_root),
                    }
                if not target.parent.is_dir():
                    raise PolicyError("The destination parent must already exist inside the workspace.")
                if mode == "append" and not target.is_file():
                    raise PolicyError("Append requires an existing regular file.")
                if mode == "overwrite" and target.exists() and not target.is_file():
                    raise PolicyError("Overwrite requires a regular file destination.")
            elif step.tool_name == "create_directory":
                target = policy.resolve_new_path(step.arguments["path"])
            elif step.tool_name == "run_command":
                if step.arguments["root_index"] != 0:
                    raise PolicyError("Commands require the primary workspace.")
                target = policy.resolve(step.arguments["working_dir"])
            elif step.tool_name in {"read_file_contents", "open_pdf"}:
                target = policy.resolve_path(step.arguments["path"], step.arguments["root_index"])
                if not target.is_file() or target.is_symlink():
                    return {"status": "denied", "goal": goal, "message": "The requested path must be an existing regular file inside an approved directory."}
                if step.tool_name == "open_pdf" and target.suffix.casefold() != ".pdf":
                    return {"status": "denied", "goal": goal, "message": "Only PDF files can be opened with the PDF viewer tool."}
            elif step.tool_name == "copy_file":
                source = policy.resolve_path(step.arguments["source_path"], step.arguments.get("source_root_index", 0))
                if not source.is_file():
                    return {"status": "denied", "goal": goal, "message": "The copy source must be an existing regular file inside an approved directory."}
                target = policy.resolve_new_path(step.arguments["destination_path"])
            elif step.tool_name == "list_directory":
                target = policy.resolve(step.arguments.get("path", "."))
            elif step.tool_name == "search_files":
                root_index = step.arguments.get("root_index")
                indexes = range(len(policy.approved_roots)) if root_index is None else (root_index,)
                search_targets = [policy.resolve(step.arguments.get("path", "."), i) for i in indexes]
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            return {"status": "denied", "goal": goal, "message": f"Plan path rejected: {exc}"}
        if step.requires_approval and not approved:
            task_control.checkpoint()
            approval_report = {
                "status": "approval_required", "goal": goal, "planner": planner_used,
                "plan": step.model_dump(), "approved_roots": [str(root) for root in policy.approved_roots],
                "message": "Review the exact operation before approving it.",
            }
            if target is not None:
                approval_report["resolved_path"] = str(target)
            if source is not None:
                approval_report["resolved_source"] = str(source)
            if step.tool_name in {"open_pdf", "write_file", "copy_file"}:
                try:
                    approval_report["file_version"] = file_version(source or target)
                except OSError as exc:
                    return {"status": "denied", "goal": goal, "message": f"Could not inspect the file. {exc}"}
            if step_reports:
                approval_report["steps"] = step_reports
            if index + 1 < len(steps):
                approval_report["remaining_steps"] = [other.model_dump() for other in steps[index + 1:]]
            return approval_report
        if step.tool_name == "inspect_active_window" and desktop_delay_seconds:
            time.sleep(desktop_delay_seconds)
        attempt_history = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            before = None
            if step.tool_name == "launch_app":
                before = app_windows.launch_snapshot(step.arguments["app_name"],
                                                     include_tabs=planner_used == "app_task" and inspection_only)
                task_control.checkpoint()
            if step.tool_name in MCP_TOOLS:
                result = registry.execute(step.tool_name, step.arguments, approved_mcp=approved)
            elif step.tool_name == "run_command" and step.requires_approval:
                result = registry.execute(step.tool_name, step.arguments, approved_command=approved)
            else:
                result = registry.execute(step.tool_name, step.arguments)
            if step.tool_name in MCP_TOOLS:
                verification = verify_mcp(policy, step.tool_name, step.arguments, result)
            elif step.tool_name == "write_file":
                verification = verify_written_file(result, target, step.arguments["content"], step.arguments["mode"])
            elif step.tool_name == "create_directory":
                verification = verify_created_directory(result, target)
            elif step.tool_name == "copy_file":
                verification = verify_copied_file(result, source, target)
            elif step.tool_name == "open_webpage":
                verification = verify_webpage_open(result, step.arguments["url"])
            elif step.tool_name == "search_web":
                verification = verify_web_search(result, step.arguments["query"], step.arguments["max_results"])
            elif step.tool_name == "inspect_active_window":
                verification = verify_desktop_inspection(result)
            elif step.tool_name == "desktop_action":
                verification = verify_desktop_action(result, step.arguments["action_type"], step.arguments["x"], step.arguments["y"])
            elif step.tool_name == "list_directory":
                verification = verify_directory_listing(result, target)
            elif step.tool_name == "search_files":
                verification = verify_file_search(
                    result,
                    search_targets,
                    step.arguments.get("query", ""),
                    step.arguments.get("match_mode", "exact"),
                    step.arguments.get("max_results", 100),
                    step.arguments.get("extensions", []),
                )
            elif step.tool_name == "semantic_search":
                verification = verify_semantic_search(result, step.arguments["query"], policy.approved_roots)
            elif step.tool_name == "run_command":
                verification = verify_command_execution(result)
            elif step.tool_name == "launch_app":
                if result.status == "success" and before is not None:
                    app_windows.bind_launch(result.output, before)
                verification = verify_app_launch(result)
            elif step.tool_name == "read_file_contents":
                verification = verify_file_contents(result, target, step.arguments["max_characters"], step.arguments["page_number"])
            elif step.tool_name == "open_pdf":
                verification = verify_pdf_open(result, target)
            else:
                return {"status": "denied", "goal": goal, "message": "No verifier is registered for the selected tool."}
            attempt_history.append({
                "attempt": attempt,
                "tool_status": result.status,
                "error_code": result.error_code,
                "verification_passed": verification.passed,
                "summary": verification.summary,
            })
            if not should_retry(step.tool_name, result, verification, attempt):
                break
        step_reports.append({"plan": step.model_dump(), "tool_result": result.model_dump(), "verification": verification.model_dump(), "attempts": len(attempt_history), "attempt_history": attempt_history})
        if result.status != "success" or not verification.passed:
            break
        task_control.verified(step_reports[-1])
        if step.tool_name in {"read_file_contents", "search_files", "list_directory",
                              "search_web", "open_webpage", "semantic_search"}:
            task_control.checkpoint()
    all_verified = len(step_reports) == len(steps) and all(
        report["tool_result"]["status"] == "success" and report["verification"]["passed"]
        for report in step_reports
    )
    if all_verified:
        status = "completed"
    elif (any(
        report["tool_result"]["status"] == "success" and report["verification"]["passed"]
        for report in step_reports[:-1]
    ) or any(
        report["plan"]["tool_name"] == "search_files"
        and report["tool_result"]["status"] == "success"
        and report["tool_result"]["output"].get("complete") is False
        for report in step_reports
    )):
        status = "partially_completed"
    else:
        status = "failed"
    report = {
        "status": status,
        "goal": goal,
        "planner": planner_used,
        "approved_roots": [str(root) for root in policy.approved_roots],
    }
    if len(step_reports) == 1:
        report.update(step_reports[0])
        tool = report["plan"]["tool_name"]
        if status != "completed" and (tool in MCP_TOOLS or tool in {"open_webpage", "search_web", "read_file_contents"}):
            report["message"] = report["tool_result"]["output"].get("detail") or report["verification"]["summary"]
    else:
        report["steps"] = step_reports
    if planner_note:
        report["planner_note"] = planner_note
    return report


def _suggest_name(path, root):
    path = root / path
    for index in range(2, 102):
        alternative = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not alternative.exists():
            return f" Try {alternative.name}."
    return ""


def _matches_intent(proposed, expected, registry: ToolRegistry) -> bool:
    """Require every normalized model argument to match deterministic user-intent parsing."""
    if proposed.tool_name != expected.tool_name:
        return False
    try:
        proposed_arguments = registry.validate_arguments(proposed.tool_name, proposed.arguments)
        expected_arguments = registry.validate_arguments(expected.tool_name, expected.arguments)
    except ToolArgumentsError:
        return False
    return proposed_arguments == expected_arguments
