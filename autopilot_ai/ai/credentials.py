"""Keep each key, selected model and revision together in one Windows credential."""

import re
from uuid import uuid4

from ..connectors import cloud_auth
from .providers import NAMES, ProviderError, model_id, models


def looks_like_key(text):
    """Catch common accidental key pastes before the chat or reviewer sees them."""
    return bool(re.search(r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{20,}|AIza[\w-]{30,}|AQ\.[\w.-]{30,})", text))


def _vault(provider, action="read", value=None):
    if provider not in NAMES:
        raise ProviderError("Unknown AI provider.")
    try:
        return cloud_auth.vault("ai-" + provider, action, value)
    except (ValueError, OSError):
        raise ProviderError("Cannot access Windows Credential Manager. Check your Windows session.") from None


def read(provider):
    entry = _vault(provider)
    if entry is None:
        return None
    if (not isinstance(entry, dict) or not model_id(provider, entry.get("model"))
            or not isinstance(entry.get("revision"), str) or not _valid(entry.get("key"))):
        raise ProviderError("Invalid saved credential. Remove the key and connect again.")
    return entry


def _valid(key):
    return isinstance(key, str) and bool(re.fullmatch(r"[A-Za-z0-9_.-]{16,512}", key))


def describe(provider):
    entry = read(provider)
    return {"id": provider, "configured": bool(entry), "model": entry["model"] if entry else ""}


def configure(provider, operation, data):
    if operation == "remove":
        _vault(provider, "delete")
        return {"id": provider, "configured": False, "model": ""}
    key = data.get("key")
    existing = None
    if key is None:
        existing = read(provider)
        key = existing["key"] if existing else None
    if not _valid(key):
        raise ProviderError("Enter a valid API key in Settings.")
    if ((provider == "openai" and key.startswith(("AIza", "AQ.")))
            or (provider == "gemini" and key.startswith("sk-"))):
        raise ProviderError("This key appears to belong to a different provider.")
    available = models(provider, key)
    if operation == "test":
        return {"models": available}
    model = data.get("model")
    if operation != "save" or model not in available:
        raise ProviderError("Select a model returned by the connection test.")
    if existing and read(provider) != existing:
        raise ProviderError("Settings changed. Test the connection again.")
    _vault(provider, "save", {"key": key, "model": model, "revision": uuid4().hex})
    return {"id": provider, "configured": True, "model": model}
