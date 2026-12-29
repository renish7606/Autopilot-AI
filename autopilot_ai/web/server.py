"""FastAPI server that wraps the existing agent behind WebSocket + REST."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from threading import BoundedSemaphore, Lock
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.request import urlopen
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from contextlib import asynccontextmanager
from typing import Literal
from fastapi.middleware.cors import CORSMiddleware

from autopilot_ai.agent import run_goal
from autopilot_ai.approvals import resume_preview
from autopilot_ai.approved_apps import load_approved_apps
from autopilot_ai.approved_dirs import load_approved_dirs
from autopilot_ai.conversation import ConversationSession
from autopilot_ai.intent import TaskRequest, approved_folders_request, word_target
from autopilot_ai.memory import TaskMemory
from autopilot_ai.connectors import manager as mcp_runtime
from autopilot_ai.connectors.catalog import SERVERS
from autopilot_ai.connectors.manager import Settings
from autopilot_ai.policy import PathPolicy
from autopilot_ai import app_sequence, questions, routines, task_control
from autopilot_ai.ai import credentials, providers, runtime


def _expire_reviews():
    now = time.monotonic()
    for key, pending in list(_pending_approvals.items()):
        if pending["expires"] <= now:
            _pending_approvals.pop(key, None)
            if key in _sessions:
                _sessions[key].interrupted(pending["preview"])


async def _cleanup_reviews():
    while True:
        await asyncio.sleep(30)
        _expire_reviews()


@asynccontextmanager
async def _lifespan(app):
    cleanup = asyncio.create_task(_cleanup_reviews())
    try:
        yield
    finally:
        cleanup.cancel()
        await asyncio.gather(cleanup, return_exceptions=True)
        await asyncio.to_thread(mcp_runtime.manager.close)


app = FastAPI(title="Autopilot AI", version="0.1.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DEFAULT_WORKSPACE = Path(__file__).resolve().parents[2] / "workspace"
_sessions: dict[str, ConversationSession] = {}
_pending_approvals: dict[str, dict[str, Any]] = {}
_active_sessions: set[str] = set()
_running: dict[str, task_control.Control] = {}
_MAX_TASKS = 4
_cloud_reviews = BoundedSemaphore(3)
_memory = TaskMemory()
_ALLOWED_ORIGINS = frozenset({
    "http://localhost:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
})
_MAX_GOAL_LENGTH = 2000
_MAX_MESSAGE_LENGTH = 16_384
_APPROVED_APPS_QUERIES = frozenset({
    "what apps are approved",
    "list approved apps",
    "show approved apps",
})


@app.websocket("/ws/agent")
async def agent_ws(ws: WebSocket) -> None:
    """Receive bounded task requests and emit execution/verification events."""
    origin = ws.headers.get("origin")
    if origin and origin not in _ALLOWED_ORIGINS:
        await ws.close(code=1008, reason="Origin is not allowed.")
        return
    await ws.accept()
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > _MAX_MESSAGE_LENGTH:
                await _send_event(ws, "error", message="WebSocket message is too large.")
                continue
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await _send_event(ws, "error", message="Message must be valid JSON.")
                continue
            if not isinstance(message, dict):
                await _send_event(ws, "error", message="Message must be a JSON object.")
                continue

            message_type = message.get("type")
            if message_type == "run_goal":
                await _handle_run_goal(ws, message)
            elif message_type in ("approve", "deny", "pause", "resume"):
                await _handle_approval(ws, message)
            else:
                await _send_event(ws, "error", message="Unsupported WebSocket message type.")
    except WebSocketDisconnect:
        return
    finally:
        for key, value in list(_pending_approvals.items()):
            if value["owner"] is ws:
                _pending_approvals.pop(key, None)
                if key in _sessions:
                    _sessions[key].interrupted(value["preview"])


class SharingDeclined(providers.ProviderError):
    pass


@asynccontextmanager
async def _running_task(ws, session, goal):
    sid = session.session_id
    control = task_control.Control()
    _running[sid] = control
    _active_sessions.add(sid)
    token = task_control.current.set(control)
    try:
        yield
    except task_control.Stopped:
        _pending_approvals.pop(sid, None)
        report = {"goal":goal, "status":"cancelled", "steps":control.verified,
                  "message":"Stopped before the next step. Completed actions were kept."}
        if control.progress:
            report["progress"] = control.progress
        if not control.verified:
            report.pop("steps")
        await asyncio.to_thread(session.record, goal, report)
        await _send_step_events(ws, report)
        await _send_event(ws, "task_failed", report=report)
    finally:
        task_control.current.reset(token)
        _running.pop(sid, None)
        _active_sessions.discard(sid)


async def _review_cloud(ws, session_id, provider, model, prompt, system):
    """Read one decision on the same socket while its task is paused before transmission."""
    identifier = str(uuid.uuid4())
    details = runtime.review_details()
    name = "Ollama" if provider == "ollama" else providers.NAMES[provider]
    message = ("Use the local model on this PC for this request?" if provider == "ollama" else
               "Only the text shown here will be shared. API charges may apply.")
    await _send_event(ws, "approval_required", approval_id=identifier, session_id=session_id,
                      cloud_provider=name, model=model, prompt=prompt, instructions=system, **details,
                      message=message + " Expires in five minutes.")
    try:
        raw = await asyncio.wait_for(ws.receive_text(), 300)
        decision = json.loads(raw) if len(raw) <= 1024 else None
    except (ValueError, RecursionError, asyncio.TimeoutError):
        decision = None
    if (not isinstance(decision, dict) or decision.get("session_id") != session_id
            or decision.get("approval_id") != identifier or decision.get("remember_app", False) is not False):
        raise providers.ProviderError("Invalid or expired sharing decision. This attempt was not sent.")
    if decision.get("type") != "approve":
        raise SharingDeclined("Fallback declined. No second request was made." if details.get("fallback") else "Nothing was shared.")
    await _send_event(ws, "planning", planner=name)


async def _handle_run_goal(ws: WebSocket, message: dict[str, Any]) -> None:
    provider = message.get("provider", "ollama")
    if (not isinstance(provider, str) or provider not in ("auto", "ollama", *providers.NAMES)
            or provider != "ollama" and (ws.headers.get("origin") not in _ALLOWED_ORIGINS
                                        or message.get("planner", "auto") != "auto")):
        await _send_event(ws, "error", message="Choose a supported provider in the local dashboard.")
        return
    loop = asyncio.get_running_loop()

    def confirm(service, model, prompt, system):
        # Called only by the synchronous generation worker. Bound simultaneous waiting
        # workers and leave the event loop free for other sessions and key removal.
        if not _cloud_reviews.acquire(blocking=False):
            raise providers.ProviderError("Other requests are awaiting review. Please try again shortly.")
        try:
            pending = asyncio.run_coroutine_threadsafe(
                _review_cloud(ws, session.session_id, service, model, prompt, system), loop)
            try:
                pending.result(timeout=310)
            except FutureTimeout:
                pending.cancel()
                raise providers.ProviderError("Sharing approval expired. Nothing was sent.") from None
        finally:
            _cloud_reviews.release()

    prepared = None
    if "routine" in message:
        if (ws.headers.get("origin") not in _ALLOWED_ORIGINS or provider != "ollama"
                or any(k in message for k in ("workspace","document_text"))):
            await _send_event(ws, "error", message="Run routines locally from the dashboard.")
            return
        try:
            prepared = await asyncio.to_thread(_memory.routines.prepare, message["routine"])
        except ValueError as exc:
            await _send_event(ws, "error", message=str(exc))
            return
    goal = prepared[0] if prepared else _validate_goal(message.get("goal"))
    if not goal:
        await _send_event(ws, "error", message="A non-empty goal of at most 2000 characters is required.")
        return
    if credentials.looks_like_key(goal):
        await _send_event(ws, "error", message="This looks like an API key. Use Settings → AI models instead of chat.")
        return
    planner = message.get("planner", "auto")
    if planner not in ("auto", "ollama", "heuristic", "langgraph"):
        await _send_event(ws, "error", message="Choose Auto, Ollama, Heuristic or LangGraph.")
        return
    if message.get("approved", False) is not False or "approval_id" in message:
        await _send_event(ws, "error", message="Start a task without approval. Review the pending operation first.")
        return
    excerpt = message.get("document_text")
    if excerpt is not None and (not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt) > 6000):
        await _send_event(ws, "error", message="Attach up to 6,000 characters of document text.")
        return
    try:
        if len(_active_sessions) >= _MAX_TASKS:
            await _send_event(ws, "error", message="Four tasks are running. Wait for one to finish before retrying.")
            return
        workspace = _resolve_workspace(message.get("workspace"))
        session = _get_or_create_session(message.get("session_id"))
    except (ValueError, OSError) as exc:
        await _send_event(ws, "error", message=str(exc))
        return

    session_id = session.session_id
    if session_id in _active_sessions:
        await _send_event(ws, "error", message="This session already has a task running.", session_id=session_id)
        return
    _expire_reviews()
    pending = _pending_approvals.get(session_id)
    if pending and pending["owner"] is not ws:
        await _send_event(ws, "error", message="Finish the pending review in the other tab or start a new chat.",
                          session_id=session_id)
        return
    _pending_approvals.pop(session_id, None)
    try:
        async with _running_task(ws, session, goal):
            await _send_event(ws, "session_created", session_id=session_id)
            with runtime.selected(provider, confirm, _memory.ai):
                await _dispatch_turn(ws, session, goal, workspace, planner, excerpt, prepared)
    except (providers.ProviderError, WebSocketDisconnect) as exc:
        _sessions.pop(session_id, None)
        if isinstance(exc, WebSocketDisconnect):
            raise
        if isinstance(exc, SharingDeclined):
            await _send_event(ws, "approval_denied", session_id=session_id, message=str(exc))
        else:
            await _send_event(ws, "error", message=str(exc), session_id=session_id, recovery="ai_settings")


async def _dispatch_turn(ws, session, goal, workspace, planner, excerpt, prepared):
    session_id = session.session_id
    if excerpt is not None and not word_target(goal):
        # Browser attachments are data only. Never route their content into a tool planner.
        await _send_event(ws, "task_started", goal=goal, session_id=session_id)
        await _send_event(ws, "planning", planner="document")
        report = await asyncio.to_thread(questions.question_list, excerpt, goal)
        if report is None:
            answer = await asyncio.to_thread(questions.ask, *questions.document_prompt(excerpt, goal))
            report = {"status": "answered" if answer else "error", "message": answer or questions.MODEL_HELP,
                      "answer": answer}
        if report["status"] == "completed":
            report["status"] = "answered"
        report.update(goal=goal, planner="document")
        await asyncio.to_thread(session.record, goal, report)
        await _send_event(ws, "task_failed" if report["status"] == "error" else "task_completed", report=report)
        return
    await _run_and_report(ws, session, goal, workspace, planner, False, prepared=prepared)


async def _handle_approval(ws: WebSocket, message: dict[str, Any]) -> None:
    session_id = message.get("session_id")
    pending = _pending_approvals.get(session_id) if isinstance(session_id, str) else None
    if (not pending or pending["owner"] is not ws or message.get("approval_id") != pending["id"]
            or session_id in _active_sessions or session_id not in _sessions):
        await _send_event(ws, "error", message="No matching operation is awaiting approval.")
        return
    if message["type"] == "approve" and len(_active_sessions) >= _MAX_TASKS:
        await _send_event(ws, "error", message="Too many active tasks. Request a fresh preview later.")
        _pending_approvals.pop(session_id, None)
        return
    # Consume before the first await to prevent races or replay, including on failure.
    del _pending_approvals[session_id]
    if message["type"] == "deny":
        state = pending["preview"].get("_sequence")
        progress = app_sequence.progress(state, "cancelled") if state else []
        async with _running_task(ws, _sessions[session_id], pending["goal"]):
            await asyncio.to_thread(_sessions[session_id].decline, pending["preview"], progress)
        await _send_event(ws, "approval_denied", session_id=session_id, message="Approval declined.",
                          progress=progress)
        return
    if time.monotonic() >= pending["expires"]:
        session = _sessions[session_id]
        resumable = session.interrupted(pending["preview"])
        hint = ("Type retry to recheck the window and review the remaining steps."
                if resumable else "Request a fresh preview.")
        await _send_event(ws, "error", message="Approval expired. " + hint)
        return
    if message["type"] in ("pause", "resume"):
        pause = message["type"] == "pause"
        if pause == pending.get("paused", False):
            await _send_event(ws, "error", message="Review state changed. Request a fresh preview.")
            return
        pending.update(paused=pause, id=str(uuid.uuid4()))
        _pending_approvals[session_id] = pending
        await _show_review(ws, session_id, pending)
        return
    if pending.get("paused"):
        await _send_event(ws, "error", message="This review was paused. Request a fresh preview.")
        return
    remember = message.get("remember_app", False)
    if not isinstance(remember, bool):
        await _send_event(ws, "error", message="Invalid permission choice.")
        return
    try:
        workspace = _resolve_workspace(pending["workspace"])
        async with _running_task(ws, _sessions[session_id], pending["goal"]):
            await _run_and_report(ws, _sessions[session_id], pending["goal"], workspace,
                                  pending["planner"], remember, pending["preview"])
    except (ValueError, OSError) as exc:
        await _send_event(ws, "error", message=f"Could not resume the operation. {exc}")


async def _run_and_report(
    ws: WebSocket,
    session: ConversationSession,
    goal: str,
    workspace: Path,
    planner: str,
    remember_app: bool,
    preview: dict[str, Any] | None = None,
    prepared=None,
) -> None:
    session_id = session.session_id
    state = (preview or {}).get("_sequence")
    if state and (control := task_control.current.get()):
        control.progress = app_sequence.progress(state, "cancelled")
    await _send_event(ws, "task_started", goal=goal, session_id=session_id,
                      progress=app_sequence.progress(state, "running") if state else [])
    await _send_event(ws, "planning", planner=planner)

    normalized_goal = goal.strip().casefold().rstrip("?.")
    if normalized_goal in _APPROVED_APPS_QUERIES or approved_folders_request(goal):
        try:
            if normalized_goal in _APPROVED_APPS_QUERIES:
                approved_values = await asyncio.to_thread(load_approved_apps)
                label = "Approved apps"
                values = sorted(approved_values)
            else:
                approved_values = await asyncio.to_thread(load_approved_dirs)
                label = "Approved dirs"
                values = [str(directory) for directory in dict.fromkeys([workspace, *approved_values])]
            meta_report = {
                "status": "completed",
                "goal": goal,
                "message": f"{label}: {', '.join(values) if values else 'None approved yet.'}",
            }
            report = await asyncio.to_thread(session.handle, goal, lambda _goal: dict(meta_report))
        except Exception as exc:
            _pending_approvals.pop(session_id, None)
            await _send_event(
                ws,
                "task_failed",
                report={"status": "error", "goal": goal, "message": f"Could not read the approved list: {exc}"},
            )
            return
        _pending_approvals.pop(session_id, None)
        await _send_event(ws, "task_completed", report=_serialize(report))
        return

    try:
        def run_task(task_goal: TaskRequest) -> dict[str, Any]:
            approved_dirs = load_approved_dirs()
            if preview is not None:
                return resume_preview(preview, workspace, approved_dirs, remember_app=remember_app)
            return run_goal(task_goal, workspace, planner=planner, approved_dirs=approved_dirs)

        if prepared is not None:
            report = await asyncio.to_thread(session.run_routine, goal,
                lambda: routines.run(prepared,workspace,load_approved_dirs()))
        elif preview is None:
            report = await asyncio.to_thread(session.handle, goal, run_task)
        else:
            report = await asyncio.to_thread(run_task, goal)
            if preview.get("provider") and preview.get("model"):
                report.update({key:preview[key] for key in ("provider","model","route_reason","fallback") if key in preview})
            await asyncio.to_thread(session.record, goal, report)
    except (providers.ProviderError, WebSocketDisconnect, task_control.Stopped):
        raise
    except Exception as exc:
        _pending_approvals.pop(session_id, None)
        await _send_event(ws, "error", message=str(exc), session_id=session_id)
        return

    await _send_step_events(ws, report)
    status = report.get("status", "error")
    if status == "approval_required":
        identifier = str(uuid.uuid4())
        _pending_approvals[session_id] = {
            "id": identifier, "expires": time.monotonic() + 300, "owner": ws,
            "goal": goal, "workspace": str(workspace), "planner": planner, "preview": report,
        }
        await _show_review(ws, session_id, _pending_approvals[session_id])
    elif status == "clarification_required":
        _pending_approvals.pop(session_id, None)
        await _send_event(
            ws,
            "clarification",
            goal=goal,
            question=report.get("question") or report.get("summary", ""),
            candidates=report.get("candidates", []),
            session_id=session_id,
        )
    elif status in {"completed", "partially_completed", "candidate_selected", "answered"}:
        _pending_approvals.pop(session_id, None)
        await _send_event(ws, "task_completed", report=_serialize(report))
    else:
        _pending_approvals.pop(session_id, None)
        await _send_event(ws, "task_failed", report=_serialize(report))


async def _show_review(ws, session_id, pending):
    report = pending["preview"]
    plan = report["plan"]
    remaining = [s.get("description") or s.get("tool_name") for s in report.get("remaining_steps", [])]
    if report.get("notepad_draft"):
        remaining.append("Review the Notepad draft")
    await _send_event(
        ws, "approval_required", goal=pending["goal"], plan=plan, approval_id=pending["id"],
        **{key: report[key] for key in ("provider","model","route_reason","fallback") if key in report},
        workspace=None if report.get("office_destination") else pending["workspace"],
        resolved_path=report.get("resolved_path"),
        resolved_source=report.get("resolved_source"), paused=pending.get("paused", False),
        remaining=remaining, planned_actions=report.get("planned_actions", []),
        progress=report.get("progress", []),
        can_remember_app=(plan["tool_name"]=="launch_app" and not plan["arguments"].get("arguments")
                          and report["planner"] not in {"langgraph_react", "app_task"}),
        message=report.get("message", "Review this operation.") + " Review expires five minutes after the first preview.",
        session_id=session_id)


async def _send_step_events(ws: WebSocket, report: dict[str, Any]) -> None:
    """Translate the existing agent report into typed step events."""
    observations = report.get("observations")
    if isinstance(observations, list) and observations:
        for index, observation in enumerate(observations):
            plan = {
                "tool_name": observation.get("action", "unknown"),
                "description": observation.get("action", ""),
            }
            await _send_event(ws, "step_start", step_index=index, plan=plan)
            await _send_event(
                ws,
                "step_done",
                step_index=index,
                plan=plan,
                tool_result=observation.get("tool_result"),
                verification=observation.get("verification"),
                attempts=1,
            )
        return

    steps = report.get("steps")
    if isinstance(steps, list) and steps:
        for index, step in enumerate(steps):
            await _send_event(ws, "step_start", step_index=index, plan=step.get("plan"))
            if step.get("tool_result"):
                await _send_event(
                    ws,
                    "step_done",
                    step_index=index,
                    plan=step.get("plan"),
                    tool_result=step.get("tool_result"),
                    verification=step.get("verification"),
                    attempts=step.get("attempts", 1),
                )
    elif report.get("plan"):
        await _send_event(ws, "step_start", step_index=0, plan=report.get("plan"))
        if report.get("tool_result"):
            await _send_event(
                ws,
                "step_done",
                step_index=0,
                plan=report.get("plan"),
                tool_result=report.get("tool_result"),
                verification=report.get("verification"),
                attempts=report.get("attempts", 1),
            )


_start_lock = Lock()
_ollama_process = None


def _model_status() -> dict:
    """Check both the listener and the selected model without loading it."""
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if "://" not in host:
        host = "http://" + host
    model = os.environ.get("AUTOPILOT_MODEL", "qwen2.5:0.5b")
    names = None
    try:
        with urlopen(f"{host}/api/tags", timeout=1.5) as response:
            data = json.load(response)
        names = {item["name"] for item in data["models"]}
    except (ValueError, OSError, TypeError, KeyError):
        pass
    return {"ollama_available": names is not None, "model": model,
            "model_ready": names is not None and (model in names or model + ":latest" in names)}


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    return {"status": "ok", **_model_status(), "workspace": str(DEFAULT_WORKSPACE), "version": "0.1.0"}


def _start_ollama():
    global _ollama_process
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/").removeprefix("http://")
    if host not in ("127.0.0.1:11434", "localhost:11434"):
        raise HTTPException(400, "Start the server configured by OLLAMA_HOST yourself.")
    with _start_lock:
        if _model_status()["ollama_available"]:
            return
        if _ollama_process is None or _ollama_process.poll() is not None:
            exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
            if os.name != "nt" or not exe.is_absolute() or not exe.is_file():
                raise HTTPException(400, "Start Ollama manually with ollama serve.")
            env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"}
            models = DEFAULT_WORKSPACE.parent / "down/models"
            if models.is_dir():
                env.setdefault("OLLAMA_MODELS", str(models))
            try:
                _ollama_process = subprocess.Popen([str(exe), "serve"], env=env, cwd=exe.parent,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW)
            except OSError:
                raise HTTPException(503, "Could not launch Ollama. Try running ollama serve.") from None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if _model_status()["ollama_available"]:
                return
            if _ollama_process.poll() is not None:
                break
            time.sleep(.4)
        raise HTTPException(503, "Ollama is still unavailable. Check whether ollama serve is running.")


@app.post("/api/ollama/start")
def start_ollama(request: Request) -> dict:
    if request.headers.get("origin") not in _ALLOWED_ORIGINS or request.headers.get("x-autopilot-start") != "1":
        raise HTTPException(403, "Use Start Ollama in the local dashboard.")
    _start_ollama()
    return get_status()


async def _ai_payload(request: Request, header="x-autopilot-ai"):
    # Parse manually: framework validation errors can echo credential-bearing inputs.
    if request.headers.get("origin") not in _ALLOWED_ORIGINS or request.headers.get(header) != "1":
        raise HTTPException(403, "Use Settings in the local dashboard.")
    raw = bytearray()
    try:
        async for block in request.stream():
            raw.extend(block)
            if len(raw) > 2048:
                raise ValueError
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid dashboard request.") from None


@app.post("/api/routines")
async def manage_routines(request: Request):
    data = await _ai_payload(request, "x-autopilot-action")
    op, sid = data.get("operation"), data.get("session")
    if sid is not None and not isinstance(sid, str):
        raise HTTPException(400, "Invalid conversation.")
    store = _memory.routines
    try:
        if op=="save" and set(data)=={"operation","session","source","name"} and sid:
            await asyncio.to_thread(store.save, sid, data["source"], data["name"])
        elif op=="remove" and set(data)=={"operation","session","id"} and isinstance(data["id"],str):
            await asyncio.to_thread(store.remove, data["id"])
        elif op!="list" or set(data)-{"operation","session"}:
            raise ValueError("Invalid routine request.")
        return {"saved":await asyncio.to_thread(store.list), "available":await asyncio.to_thread(store.available,sid)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/sessions/{session_id}/manage")
async def manage_session(session_id: str, request: Request):
    data = await _ai_payload(request, "x-autopilot-action")
    op = data.get("operation")
    if op=="stop":
        control = _running.get(session_id)
        if not control or data.get("control_id")!=control.id:
            raise HTTPException(409, "This task has already finished.")
        control.stop.set()
        return {"stopping":True}
    if op not in ("forget","clear") or data!={"operation":op,"confirm":True} or data["confirm"] is not True:
        raise HTTPException(400, "Confirm the conversation action first.")
    _expire_reviews()
    if session_id in _active_sessions or session_id in _pending_approvals:
        raise HTTPException(409, "Finish the current task or dismiss its review first.")
    _active_sessions.add(session_id)
    try:
        await asyncio.to_thread(_memory.clear_session,session_id,history=op=="clear")
        _sessions.pop(session_id,None)
    finally:
        _active_sessions.discard(session_id)
    return {"completed":True}


@app.post("/api/ai/overview")
async def ai_overview(request: Request):
    await _ai_payload(request)
    def overview():
        profiles = {}
        for name in providers.NAMES:
            try:
                profiles[name] = credentials.describe(name)
            except providers.ProviderError:
                continue
        return {"profiles":profiles, "preferences":_memory.ai.preferences()}
    return await asyncio.to_thread(overview)


@app.get("/api/readiness")
def readiness():
    from autopilot_ai.readiness import checks
    return {"checks":checks(DEFAULT_WORKSPACE.parent, DEFAULT_WORKSPACE)}


@app.post("/api/ai/preferences")
async def ai_preferences(request: Request):
    data = await _ai_payload(request)
    try:
        if not data:
            return await asyncio.to_thread(_memory.ai.preferences)
        return await asyncio.to_thread(_memory.ai.update, data)
    except ValueError:
        raise HTTPException(400, "Invalid or outdated AI preferences. Reload Settings and try again.") from None


@app.post("/api/ai/usage")
async def ai_usage(request: Request):
    data = await _ai_payload(request)
    days = data.get("days", 30)
    if set(data) - {"days"} or type(days) is not int or days not in (1, 7, 30):
        raise HTTPException(400, "Choose today, 7 days or 30 days.")
    return {"days":days, "models":await asyncio.to_thread(_memory.ai.usage, days)}


@app.post("/api/ai/reset-usage")
async def reset_ai_usage(request: Request):
    data = await _ai_payload(request)
    if set(data) != {"confirm"} or data.get("confirm") is not True:
        raise HTTPException(400, "Confirm clearing local usage first.")
    await asyncio.to_thread(_memory.ai.reset)
    return {"cleared":True}


@app.post("/api/ai/{provider}/{operation}")
async def ai_settings(request: Request, provider: Literal["gemini", "openai"],
                      operation: Literal["status", "test", "save", "remove"]):
    data = await _ai_payload(request)
    if set(data) - {"key", "model"}:
        raise HTTPException(400, "Invalid AI settings request.")
    try:
        if operation == "status":
            return await asyncio.to_thread(credentials.describe, provider)
        if operation in {"test", "save"}:
            settings = await asyncio.to_thread(runtime.preferences, _memory.ai)
            if settings.privacy == "local":
                raise providers.ProviderError("Local AI only is enabled. Change AI privacy before connecting a cloud model.")
        return await asyncio.to_thread(credentials.configure, provider, operation, data)
    except providers.ProviderError as exc:
        raise HTTPException(400, str(exc)) from None


def _check_mcp_request(request: Request) -> None:
    # Require both a trusted browser origin and a non-simple request for changes.
    if request.headers.get("origin") not in _ALLOWED_ORIGINS or request.headers.get("x-autopilot-mcp") != "1":
        raise HTTPException(status_code=403, detail="Use the local MCP connections panel.")


def _mcp_policy():
    return PathPolicy(DEFAULT_WORKSPACE, load_approved_dirs())


McpServer = Literal["git", "playwright", "windows", "office", "github", "gmail", "drive"]
CloudServer = Literal["github", "gmail", "drive"]


@app.post("/api/mcp/{server}/account")
async def connect_account(request: Request, server: CloudServer) -> dict:
    _check_mcp_request(request)
    # Avoid request validation errors echoing credentials to the dashboard.
    try:
        raw = bytearray()
        async for block in request.stream():
            raw.extend(block)
            if len(raw) > 16384:
                raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid account details.") from None
    try:
        await asyncio.to_thread(mcp_runtime.manager.set_account, server, data)
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return mcp_runtime.manager.describe(server)


@app.delete("/api/mcp/{server}/account")
def disconnect_account(request: Request, server: CloudServer) -> dict:
    _check_mcp_request(request)
    try:
        mcp_runtime.manager.set_account(server, None)
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return mcp_runtime.manager.describe(server)


@app.get("/api/mcp")
def mcp_connections() -> dict:
    return {"servers": [mcp_runtime.manager.describe(name) for name in SERVERS]}


@app.put("/api/mcp/{server}")
def configure_mcp(request: Request, server: McpServer, settings: Settings) -> dict:
    _check_mcp_request(request)
    try:
        mcp_runtime.manager.configure(server, settings, _mcp_policy() if settings.enabled else None)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return mcp_runtime.manager.describe(server)


@app.post("/api/mcp/{server}/test")
def test_mcp_connection(request: Request, server: McpServer) -> dict:
    _check_mcp_request(request)
    try:
        mcp_runtime.manager.test(server, _mcp_policy())
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return mcp_runtime.manager.describe(server)


class PdfSource(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


@app.post("/api/preview/pdf")
def preview_pdf(request: Request, source: PdfSource) -> Response:
    """Return the exact PDF that was read, rechecking the current folder policy."""
    if request.headers.get("origin") not in _ALLOWED_ORIGINS or request.headers.get("x-autopilot-preview") != "1":
        raise HTTPException(403, "Use the local dashboard to preview documents.")
    path = Path(source.path)
    if not path.is_absolute() or path.suffix.lower() != ".pdf" or ":" in str(path)[len(path.drive):]:
        raise HTTPException(400, "Choose a PDF from an approved folder.")
    limit = 32 * 1024 * 1024
    try:
        policy = PathPolicy(DEFAULT_WORKSPACE, load_approved_dirs())
        for index, root in enumerate(policy.approved_roots):
            if path.is_relative_to(root):
                target = policy.resolve_path(str(path.relative_to(root)), index)
                if target.suffix.lower() != ".pdf" or not target.is_file():
                    break
                with target.open("rb") as stream:
                    data = stream.read(limit + 1)
                if len(data) > limit:
                    raise HTTPException(413, "PDF preview is limited to 32 MB.")
                if hashlib.sha256(data).hexdigest() != source.sha256:
                    raise HTTPException(409, "The file changed. Read it again to refresh the preview.")
                return Response(data, media_type="application/pdf",
                                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    except (ValueError, OSError, RuntimeError):
        pass
    raise HTTPException(403, "This PDF is no longer available in an approved folder.")


@app.get("/api/sessions")
async def list_sessions() -> dict[str, list[dict[str, Any]]]:
    """Summarize recently active task sessions."""
    return {"sessions": await asyncio.to_thread(_memory.session_summaries)}


@app.get("/api/sessions/{session_id}/history")
async def session_history(session_id: str) -> dict[str, Any]:
    """Return recent persisted actions for one session."""
    history = await asyncio.to_thread(_memory.get_recent_history, session_id, 50)
    return {"session_id": session_id, "history": history}


@app.get("/api/approved-dirs")
async def list_approved_directories() -> dict[str, list[str]]:
    directories = await asyncio.to_thread(load_approved_dirs)
    return {"approved_dirs": [str(directory) for directory in directories]}


@app.get("/api/approved-apps")
async def list_approved_applications() -> dict[str, list[str]]:
    applications = await asyncio.to_thread(load_approved_apps)
    return {"approved_apps": sorted(applications)}


@app.post("/api/rag/index")
async def trigger_rag_indexing() -> dict[str, Any]:
    """Index the workspace and currently approved directories in a worker thread."""
    from autopilot_ai.rag.indexer import index_workspace

    try:
        approved_dirs = await asyncio.to_thread(load_approved_dirs)
        result = await asyncio.to_thread(index_workspace, DEFAULT_WORKSPACE, list(approved_dirs))
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Semantic indexing could not complete: {exc}") from exc
    return {"status": "ok", **result}


@app.get("/api/rag/stats")
async def rag_index_stats() -> dict[str, Any]:
    """Return the local semantic-search index size and storage path."""
    from autopilot_ai.rag.store import collection_stats

    try:
        return await asyncio.to_thread(collection_stats)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _validate_goal(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    goal = value.strip()
    if not goal or len(goal) > _MAX_GOAL_LENGTH:
        return None
    return goal


def _cache_session(session: ConversationSession) -> ConversationSession:
    # Inactive file selections are recoverable from SQLite. Active tasks and
    # pending approvals must keep their original session until they finish.
    _expire_reviews()
    for key in list(_sessions):
        if len(_sessions) < 64:
            break
        if key not in _active_sessions and key not in _pending_approvals:
            _sessions.pop(key)
    _sessions[session.session_id] = session
    return session


def _get_or_create_session(value: Any) -> ConversationSession:
    if value is None:
        return _cache_session(ConversationSession(_memory))
    if not isinstance(value, str):
        raise ValueError("Session ID must be a UUID string.")
    try:
        session_id = str(uuid.UUID(value))
    except ValueError as exc:
        raise ValueError("Session ID must be a valid UUID.") from exc
    if session_id in _sessions:
        session = _sessions.pop(session_id)
        _sessions[session_id] = session
        return session
    return _cache_session(ConversationSession(_memory, session_id))


def _resolve_workspace(value: Any) -> Path:
    if value is None:
        value = str(DEFAULT_WORKSPACE)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Workspace must be a directory path.")
    try:
        workspace = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Workspace does not exist or cannot be resolved: {value}") from exc
    if not workspace.is_dir():
        raise ValueError("Workspace must be an existing directory.")
    approved_roots = [DEFAULT_WORKSPACE, *load_approved_dirs()]
    for root in approved_roots:
        try:
            resolved_root = root.expanduser().resolve(strict=True)
            workspace.relative_to(resolved_root)
            return workspace
        except (ValueError, OSError, RuntimeError):
            continue
    raise ValueError("Workspace must be inside the default workspace or an approved directory.")


async def _send_event(ws: WebSocket, event: str, **payload: Any) -> None:
    if event=="task_started" and (control := task_control.current.get()):
        payload["control_id"] = control.id
    await ws.send_text(json.dumps({"event": event, **payload}, ensure_ascii=False, default=str))


def _serialize(value: Any) -> Any:
    """Make reports JSON-safe, including any Path values from integrations."""
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))
