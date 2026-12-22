"""Cheap routing decisions made before any model is loaded."""

import re
from typing import Any


def route_request(goal: str) -> tuple[str, dict[str, Any] | None]:
    text = " ".join(goal.casefold().strip(" \t.?!").split())
    if text in {"hello", "hi", "hey", "help", "what can you do", "what can you help me with"}:
        return "conversation", {
            "goal": goal, "planner": "local", "status": "answered",
            "message": "I can find and read files, search indexed documents or the web, inspect windows, "
                       "and preview changes. Try “Find PDFs” followed by “Read the second one”.",
        }
    if re.fullmatch(r"(?:please )?(?:read|open) (?:it|that|this|(?:the )?(?:first|second|third|fourth|fifth|\d+)(?: one| file| result)?)", text):
        return "clarify", {"goal": goal, "status": "clarification_required",
                           "question": "Which file do you mean? Give its path or search for it first."}
    if re.fullmatch(r'(?:read|open) "[^"]+"', text):
        return "direct", None
    # Never reinterpret literal command arguments, typed text or file content as tasks.
    if re.match(r"^(?:please )?(?:run|execute|type|write|append|save|overwrite|replace|create|add)\b", text):
        return "direct", None
    if (re.match(r"^(?:please )?(?:summari[sz]e|compare|analy[sz]e|organize|explain)\b", text)
            or re.search(r"\b(?:and|then) (?:read|summari[sz]e|compare|analy[sz]e|explain)\b", text)
            or re.match(r"^(?:find|show|list) (?:the )?(?:latest|newest|oldest|most recent)\b", text)):
        return "langgraph", None
    return "direct", None
