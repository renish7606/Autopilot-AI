"""Request-scoped text generation, independent of MCP and the tool planner."""

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
import os
import sqlite3
from typing import Callable

from ..planner import ModelPlannerError, request_ollama_chat
from ..task_control import checkpoint
from . import credentials, providers
from .providers import ProviderError
from .state import Preferences, ProviderState


@dataclass
class Selection:
    provider: str
    confirm: Callable[[str, str, str, str], None]
    state: ProviderState | None = None
    used_model: str = ""
    used_provider: str = ""
    reason: str = ""
    fallback: str = ""


_selection: ContextVar[Selection | None] = ContextVar("answer_provider", default=None)
_purpose = ContextVar("generation_purpose", default="context")


@contextmanager
def general_information(enabled=True, *, previous=False):
    """Opt in only for knowledge questions and their own conversational follow-ups."""
    token = _purpose.set(("followup" if previous else "question") if enabled else "context")
    try:
        yield
    finally:
        _purpose.reset(token)


@contextmanager
def selected(provider, confirm, state=None):
    choice = Selection(provider, confirm, state)
    token = _selection.set(choice)
    try:
        yield choice
    finally:
        _selection.reset(token)


def label(report):
    choice = _selection.get()
    if choice and choice.used_model:
        report.update(provider=choice.used_provider, model=choice.used_model, route_reason=choice.reason)
        if choice.fallback:
            report["fallback"] = choice.fallback


def review_details():
    choice = _selection.get()
    return {"route_reason": choice.reason, "fallback": choice.fallback} if choice else {}


def dashboard_state():
    choice = _selection.get()
    return choice.state if choice else None


def preferences(state):
    try:
        return state.preferences() if state else Preferences()
    except (sqlite3.Error, ValueError):
        raise ProviderError("Could not verify AI privacy settings. Check Settings before retrying.") from None


def _routes(provider, purpose, policy):
    """Decide eligibility before opening any credentials or sending a request."""
    if provider == "ollama":
        return ["ollama"], "Local model selected"
    if policy.privacy == "local":
        return ["ollama"], "Local AI only"
    if policy.privacy == "no_context" and purpose in {"context", "followup"}:
        return ["ollama"], "Added context stays local"
    if provider != "auto":
        return [provider], "Selected in the dashboard"
    if purpose == "context":
        return ["ollama"], "Auto keeps document and tool context local"
    first = policy.planning if purpose == "planning" else policy.questions
    reason = {"planning": "Auto · App planning", "followup": "Auto · Question follow-up",
              "question": "Auto · General questions"}[purpose]
    if first == "ollama":
        return ["ollama"], reason
    other = "openai" if first == "gemini" else "gemini"
    return [first, other, "ollama"], reason


def generate(prompt, system, timeout, *, schema=None, cloud_plan=False):
    choice = _selection.get()
    state = dashboard_state()
    selected_id = choice.provider if choice else "ollama"
    policy = preferences(state)
    routes, reason = _routes(selected_id, "planning" if cloud_plan else _purpose.get(), policy)
    if choice:
        choice.reason, choice.fallback = reason, ""
    failure = ""
    for provider in routes:
        checkpoint()
        local = provider == "ollama"
        if local:
            if cloud_plan:
                if failure:
                    raise ProviderError(failure)
                return None  # Offline app shortcuts stay deterministic.
            model = os.environ.get("AUTOPILOT_MODEL", "qwen2.5:0.5b")
        else:
            entry = credentials.read(provider)
            if not entry:
                if selected_id == "auto":
                    continue
                raise ProviderError(f"Connect {providers.NAMES[provider]} in Settings → AI models first.")
            if credentials.looks_like_key(prompt):
                raise ProviderError("The request may contain an API key. Remove credentials before sharing text.")
            model, revision = entry["model"], entry["revision"]
            del entry
        if not local or failure:
            if preferences(state) != policy:
                raise ProviderError("AI preferences changed. Please ask again.")
            choice.fallback = failure
            choice.confirm(provider, model, prompt, system)
            if preferences(state) != policy:
                raise ProviderError("AI preferences changed during review. Please ask again.")
        if not local:
            entry = credentials.read(provider)
            if not entry or entry["revision"] != revision or entry["model"] != model:
                raise ProviderError("AI settings changed during review. Please ask again.")
        try:
            checkpoint()
            with state.measure(provider, model, policy) if state else nullcontext():
                if local:
                    answer = request_ollama_chat(prompt, system, timeout, schema=schema, local_only=True)
                else:
                    answer = providers.complete(provider, entry["key"], model, prompt, system, timeout, schema)
        except ModelPlannerError:
            # Local failures become actionable task reports in questions.ask.
            if choice and local:
                choice.used_provider, choice.used_model = provider, model
            raise
        except providers.Unavailable as exc:
            if failure:
                raise providers.Unavailable(f"Backup also failed. {exc} No further request was made.") from None
            if selected_id != "auto" or policy.fallback != "ask":
                raise
            failure = str(exc)
            continue
        finally:
            if not local:
                del entry
        if choice:
            choice.used_provider, choice.used_model = provider, model
        checkpoint()
        return answer
    raise ProviderError(failure or "No eligible AI model is available.")
