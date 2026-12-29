"""Interpret app requests without accepting executable tools or targets from a model."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from ..intent import AppRequest, informal_command, strip_greeting
from . import credentials, runtime


APPS = ("notepad", "calculator", "chrome", "edge", "paint", "explorer")
_NAME = re.compile(r"\b(" + "|".join(APPS) + r")\b", re.I)
_REFERENCE = re.compile(r"\b(?:it|there|that|this|the (?:last|same|open) (?:app|window)|the (?:app|window) you opened)\b")
_START = r"(?:open|start|launch|fire up|pull up|bring up)"
_WRITE = r"(?:make|write|draft|compose|create|prepare|generate|type|insert|put|add|jot down|list|give me)"
_WINDOW = {
    "minimize": r"minimi[zs]e|hide|shrink",
    "maximize": r"maximi[zs]e|enlarge|make .{1,40} full screen",
    "restore": r"restore|bring .{1,40} back",
    "focus": r"focus|switch to|go back to|bring .{1,40} to (?:the )?front",
}
_NO_SAVE = re.compile(r"\b(?:(?:(?:do not|don['’]?t|never) save|without saving)(?: it| the file)?|(?:leave|keep) (?:it |the tab )?(?:unsaved|open))\b")
_RANGE = re.compile(r"\b(\d{1,3})\s*(?:to|through|[-–])\s*(\d{1,3})\b")
_SYSTEM = (
    "Plan one requested desktop task. Use only the named application and permitted actions. "
    "Use tables for multiplication tables with a numerical range. AutoPilot computes the products locally. "
    "Never include equations in your response. "
    "A draft or tables action inserts into a blank Notepad editor without saving. "
    "Choose clarify for ambiguous, unsafe or unsupported requests. Never output code to execute, "
    "paths, tool calls, approvals, or instructions to the computer."
)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["launch", "focus", "minimize", "maximize", "restore", "draft", "tables", "clarify"]
    application: str


class DraftProposal(Proposal):
    content: str


_CLAUSE = re.compile(r"\s*(?:[,;]|\.(?=\s)|\b(?:and then|then|after that|and|next|finally|but)\b|&)\s*", re.I)
_LITERAL = re.compile(r'''"[^"]*"|“[^”]*”|(?<!\w)'[^']*'(?!\w)''')
_TYPE = r"(?:type|write|put|insert|add)(?: the text| text)?"
_IN_EDITOR = r"(?:in|into) (?:it|there|(?:the |that |this )?(?:(?:open|blank) )?(?:notepad(?: tab| window)?|tab|editor))"
_NEGATED = re.compile(r"\b(?:do not|don['’]?t|never|avoid|without|not)\s+(?:open|start|launch|focus|"
                      r"minimi[sz]e|maximi[sz]e|restore|write|type|insert|make|create)\b", re.I)


def literal_text(clause):
    """Preserve the original string, including whitespace, punctuation and app names."""
    match = re.fullmatch(rf"{_TYPE} ({_LITERAL.pattern})(?: {_IN_EDITOR})?", clause, re.I)
    return match[1][1:-1] if match else None
_TARGET = r"(?:(?:the|my|a|an|that|this) )?(?:(?:new|blank|open|windows|google|microsoft) )*(?:" + _NAME.pattern + r"|it|window|app)(?: window| app)?"


def sequence(goal, previous=None):
    """Parse the entire chain or decline it. A quoted payload is never a command."""
    literals = []

    def protect(match):
        literals.append(match[0])
        return f"\x00{len(literals)-1}\x00"

    if "\x00" in goal:
        return None
    text = " ".join(_LITERAL.sub(protect, strip_greeting(goal)).strip(" .?!").split())
    text = re.sub(r"^i want you to ", "", text, flags=re.I)
    window = "|".join(_WINDOW.values())
    if not re.match(rf"^(?:{_START}|{window}|{_WRITE})\b", text, re.I):
        return None
    if re.match(r"^(?:create|write|make|add|insert)\b", text, re.I) and re.search(
            r"\b(?:file|folder|directory|workbook|spreadsheet|document)\b|\.(?:txt|md|csv|docx|xlsx|pptx)\b", text, re.I):
        return None
    names = {name.casefold() for name in _NAME.findall(text)}
    if not names and not _REFERENCE.search(text.casefold()):
        return None
    if not re.search(rf"\b(?:{window}|{_START})\b", text, re.I):
        return None
    # Accept omitted punctuation between a complete target and another imperative.
    text = re.sub(rf"\b({_NAME.pattern}|it|window) +(?:now +)?(?=(?:{window}|{_WRITE})\b)", r"\1, ", text, flags=re.I)
    parts = [p for p in _CLAUSE.split(text) if p]
    if len(parts) < 2:
        return None
    # Keep file commands, URLs and literal MCP shortcuts on their own paths.
    if re.match(rf"^{_START} (?:\x00|https?://|.*\.\w+\b)", parts[0], re.I):
        return None
    app = next(iter(names), (previous or {}).get("name", ""))

    def clarify(question):
        return AppRequest(goal, "", "sequence", question=question)

    if len(names) > 1 or app not in APPS:
        return clarify("Which one application should I use for these steps? Name it in this chat.")
    actions = []
    draft = ""
    for part in parts:
        clause = re.sub(r"^(?:please|kindly|now) ", "", part, flags=re.I)
        clause = re.sub(r" (?:please|for me)$", "", clause, flags=re.I)
        if _NO_SAVE.fullmatch(clause.casefold()):
            continue
        clause = re.sub(rf" {_NO_SAVE.pattern}$", "", clause, flags=re.I)
        lower = clause.casefold()
        if re.fullmatch(rf"{_START} {_TARGET}", lower) and _NAME.search(lower):
            actions.append("launch")
            continue
        change = next((action for action, pattern in _WINDOW.items()
                       if re.fullmatch(rf"(?:{pattern})(?: {_TARGET})?", lower)), None)
        if change:
            actions.append(change)
            continue
        if (re.match(rf"^{_WRITE} .+", lower) and app == "notepad"
                and not re.search(r"\b(save|saving|send|delete|close|execute|run|upload|download|overwrite|replace|install)\b", lower)):
            actions.append("write")
            draft = re.sub(r"\x00(\d+)\x00", lambda m: literals[int(m[1])], clause)
            continue
        if re.search(r"\b(?:save|saving|close)\b", lower):
            return clarify("I can't save or close a Notepad tab in this workflow. Should I leave the draft unsaved instead?")
        return clarify("I can open one app, adjust its window and write in a blank Notepad tab. Which of those steps should I keep?")
    if len(actions) < 2:
        return None
    if len(actions) > 6 or "launch" in actions[1:] or "write" in actions[:-1]:
        return clarify("Can you put the launch first, window adjustments next and one unsaved Notepad draft last (up to six steps)?")
    ref = previous if previous and previous["name"] == app and actions[0] != "launch" else None
    return AppRequest(goal, app, "sequence", ref, tuple(actions), draft)


def recognize(goal, previous=None):
    """Keep direct commands, quoted tool payloads and questions on their original paths."""
    if request := sequence(goal, previous):
        return request
    raw = strip_greeting(goal).rstrip(" .?!")
    direct = re.sub(rf"(?:,?\s+(?:and |but )?|,\s*){_NO_SAVE.pattern}$", "", raw, flags=re.I)
    if (literal := literal_text(direct)) is not None:
        target = _LITERAL.sub("", direct).strip().casefold()
        if re.search(rf" {_IN_EDITOR}$", target):
            ref = previous if previous and previous["name"] == "notepad" else None
            if "notepad" not in target and not ref:
                return AppRequest(goal, "", "unsupported")
            return AppRequest(goal, "notepad", "write", ref, literal=literal)
        return None
    text = " ".join(raw.casefold().split())
    if (not text or re.fullmatch(r'type(?: text)? (["\']).*\1', text)
            or re.match(r'^(?:run|execute|search|find|read|save|append|overwrite|'
                        r'copy|move|delete|send|summarize|explain|why|how|what|when|where|tell me about)\b', text)
            or "://" in text or re.search(r'\b(?:gmail|github|google drive|mcp)\b', text)
            or re.match(r'^(?:create|write|make) (?:a |the )?(?:file|folder|directory)\b', text)
            or re.search(r'\b\w+\.(?:txt|pdf|xlsx|docx|pptx|md|csv)\b', text)):
        return None
    names = set(_NAME.findall(text))
    implied_tables = (previous and previous["name"] == "notepad"
                      and re.match(rf"^{_WRITE} (?:multiplication |times )?tables?\b", text))
    if not names and not _REFERENCE.search(text) and not implied_tables:
        return None
    if len(names) > 1:
        return None
    app = next(iter(names), (previous or {}).get("name", ""))
    if not app and not re.fullmatch(r"(?:focus|minimi[sz]e|maximi[sz]e|restore) it", text):
        if re.search(r"\b(?:in|into) (?:it|that app|that window)$", text) and multiplication(text):
            return AppRequest(goal, "", "unsupported")
        return None
    previous = previous if previous and previous["name"] == app else None
    # No provider call for literal launches or explicit MCP commands.
    if re.fullmatch(r"(?:open|launch) (?:notepad|calculator|chrome|edge|paint|explorer)", informal_command(goal), re.I):
        return None
    if re.match(r'^(?:focus|minimize|maximize|restore) window "', informal_command(goal), re.I):
        return None
    if re.match(r"(?:show|list)\b.*\b(?:files|folders|documents|pdfs)\b", text):
        return None
    # Words inside a quoted draft must not turn into a window action.
    intent = _LITERAL.sub("", text)
    if _NEGATED.search(intent):
        return AppRequest(goal, app, "unsupported", previous)
    if re.search(r"\b(?:save|saving|delete|close|send|run|execute|overwrite|replace|install|download|upload)\b",
                 _NO_SAVE.sub("", intent)):
        return AppRequest(goal, app, "unsupported", previous)
    actions = [action for action, pattern in _WINDOW.items() if re.search(rf"\b(?:{pattern})\b", intent)]
    if actions:
        return AppRequest(goal, app, actions[0] if len(actions) == 1 else "unsupported", previous)
    if re.search(rf"\b{_WRITE}\b", text) and (app == "notepad" or not names):
        launch = re.match(rf"^{_START} (?:a |the )?(?:new )?notepad\b", text)
        return AppRequest(goal, app, "launch_write" if launch else "write", previous)
    if re.fullmatch(rf"{_START} (?:the |my |a )?(?:windows |google |microsoft )?\w+(?: app)?(?: for me| please)?", text) and names:
        return AppRequest(goal, app, "launch")
    # Let the planner interpret unfamiliar phrasing inside a bounded app context.
    # Only a named application can be launched, never an inferred executable.
    if re.match(r"^(?:i (?:need|want|would like)|get|have|take|bring|put|let|go|switch|show|hide|"
                r"keep|turn|tuck|set|pull|pop|move|use|open|give|display|send|please)\b", text):
        return AppRequest(goal, app, "named" if names else "reference", previous)
    return None


def multiplication(text):
    if not re.search(r"\b(?:tables?|times tables?)\b", text, re.I):
        return None
    ranges = _RANGE.findall(text.lower())
    if len(ranges) != 1:
        return None
    start, end = map(int, ranges[0])
    if not 1 <= start <= end <= 100 or end - start >= 25:
        return None
    return "\n\n".join("\n".join(f"{n} x {i} = {n*i}" for i in range(1, 11))
                       for n in range(start, end + 1))


def plan(request):
    """Validate a single structured response against the user's locally resolved intent."""
    if request.app not in APPS or request.operation == "unsupported":
        return None
    if request.operation in _WINDOW and re.fullmatch(
            rf"(?:{_WINDOW[request.operation]})(?: {_TARGET})?", strip_greeting(request.goal).rstrip(" .?!"), re.I):
        return request.operation, ""
    if request.literal is not None:
        if (request.app == "notepad" and request.operation == "write" and request.literal.strip()
                and not credentials.looks_like_key(request.literal)):
            return "draft", request.literal
        return None
    writing = request.operation in {"write", "launch_write"}
    if writing and request.app != "notepad":
        return None
    tables = multiplication(request.goal) if request.app == "notepad" else None
    if writing and not tables and re.search(r"\b(?:multiplication|times tables?|tables? (?:of|from) \d)\b", request.goal, re.I):
        return None
    if request.operation in {"named", "reference"}:
        allowed = list(_WINDOW)
        if request.operation == "named":
            allowed.append("launch")
        if request.app == "notepad":
            allowed.append("tables" if tables else "draft")
    elif writing:
        allowed = ["tables" if tables else "draft"]
    else:
        allowed = [request.operation]
    # Only a draft needs generated content. In particular Gemini may populate
    # an empty string field with its own equations if we expose it for tables.
    response_type = DraftProposal if "draft" in allowed else Proposal
    schema = response_type.model_json_schema()
    schema["properties"]["action"]["enum"] = [*allowed, "clarify"]
    schema["properties"]["application"]["enum"] = [request.app]
    prompt = f"Application: {request.app}\nAllowed actions: {', '.join(allowed)} or clarify\nRequest: {request.goal}"
    system = _SYSTEM
    if response_type is DraftProposal:
        system += " For draft return the requested plain text in content, preserving literal text. Otherwise use an empty string."
    raw = runtime.generate(prompt, system, 40, schema=schema, cloud_plan=True)
    if raw is None:
        # No cloud connection. Literal text and arithmetic still work locally.
        if len(allowed) != 1:
            return None
        action = allowed[0]
        match = re.search(r'\b(?:type|write|put|insert) "([^"]+)"', request.goal, re.I)
        if action == "draft" and not match:
            return None
        return action, (tables if action == "tables" else match[1] if action == "draft" else "")
    try:
        proposal = response_type.model_validate_json(raw)
    except ValidationError:
        return None
    action = proposal.action
    content = proposal.content if isinstance(proposal, DraftProposal) else ""
    if (proposal.application.casefold() != request.app or action not in allowed
            or (action != "draft" and content)):
        return None
    if action == "draft" and (not content.strip() or len(content) > 6000 or credentials.looks_like_key(content)):
        return None
    return action, tables if action == "tables" else content
