"""Short-lived SDK clients. Only the two official HTTPS endpoints are allowed."""

from contextlib import contextmanager
from itertools import islice
import re

import httpx

from .state import tokens


NAMES = {"openai": "OpenAI", "gemini": "Gemini"}
_HOSTS = {"openai": "api.openai.com", "gemini": "generativelanguage.googleapis.com"}


class ProviderError(Exception):
    """Only messages safe for display. Do not forward SDK exceptions or bodies."""


class Unavailable(ProviderError):
    """Only a transient failure can trigger a separate fallback review."""


def _transport(provider, timeout):
    def guard(request):
        if (request.url.scheme != "https" or request.url.host != _HOSTS[provider]
                or request.url.port not in (None, 443) or "key" in request.url.params):
            raise ProviderError("Blocked an unexpected provider endpoint.")

    return httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False,
                        event_hooks={"request": [guard]})


@contextmanager
def _client(provider, key, timeout):
    try:
        with _transport(provider, timeout) as http:
            if provider == "openai":
                from openai import OpenAI
                with OpenAI(api_key=key, base_url="https://api.openai.com/v1", max_retries=0,
                            timeout=timeout, http_client=http) as client:
                    yield client
            else:
                from google import genai
                from google.genai import types
                options = types.HttpOptions(
                    base_url="https://generativelanguage.googleapis.com", api_version="v1beta",
                    httpx_client=http, timeout=int(timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1))
                with genai.Client(api_key=key, vertexai=False, http_options=options) as client:
                    yield client
    except ProviderError:
        raise
    except ImportError:
        raise ProviderError("Install the project dependencies to use this provider.") from None
    except Exception as exc:
        status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        message = {
            400: "The request was rejected. Check the API key and selected model.",
            401: "The API key was rejected. Replace it in Settings → AI models.",
            403: "Access denied. Check the API key and model permissions.",
            404: "Model unavailable. Refresh the model list in Settings.",
            429: "Quota or rate limit reached. Check billing or try again later.",
        }.get(status, "Request failed. Check your connection and provider settings.")
        chain = [exc, exc.__cause__, exc.__context__]
        timed_out = status == 408 or (status is None and any("timeout" in type(item).__name__.lower() for item in chain))
        # An explicit authentication or permission failure takes precedence over nested transport errors.
        transient = (timed_out or status in (429, 500, 502, 503, 504)
                     or status is None and (any(isinstance(item, httpx.TransportError) for item in chain)
                                            or type(exc).__name__ == "APIConnectionError"))
        if timed_out:
            message = "The request timed out. Check your connection before retrying. The provider may still count the request."
        elif status in (500, 502, 503, 504):
            message = "The service is temporarily unavailable. Try again later or choose another model."
        error = Unavailable if transient else ProviderError
        raise error(f"{NAMES[provider]} · {message}") from None


def model_id(provider, name):
    prefix = "gpt-" if provider == "openai" else "gemini-"
    return (isinstance(name, str) and name.startswith(prefix)
            and bool(re.fullmatch(r"[A-Za-z0-9._-]{5,100}", name))
            and not re.search(r"(?:image|audio|embedding|realtime|tts|transcribe|live|video|robotics)", name, re.I))


def models(provider, key):
    """List candidate text models, without generating tokens or sharing user data."""
    with _client(provider, key, 12) as client:
        if provider == "openai":
            names = (item.id for item in client.models.list().data)
        else:
            page = client.models.list(config={"page_size": 100})
            names = ((item.name or "").removeprefix("models/") for item in islice(page, 100)
                     if "generateContent" in (item.supported_actions or []))
        available = sorted({name for name in names if model_id(provider, name) and key not in name})
    if not available:
        raise ProviderError("No compatible text models were listed for this key.")
    return available


def complete(provider, key, model, prompt, system, timeout, schema=None):
    with _client(provider, key, timeout) as client:
        if provider == "openai":
            options = {}
            if schema:
                options["text"] = {"format": {"type": "json_schema", "name": "autopilot_response", "strict": True,
                                              "schema": {**schema, "additionalProperties": False}}}
            result = client.responses.create(model=model, instructions=system, input=prompt,
                                             store=False, max_output_tokens=2400, **options)
            if usage := getattr(result, "usage", None):
                tokens(getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None),
                       getattr(usage, "total_tokens", None))
            answer = result.output_text if result.status == "completed" else None
        else:
            config = {"system_instruction": system, "max_output_tokens": 2400,
                      "automatic_function_calling": {"disable": True}}
            if schema:
                config.update(response_mime_type="application/json", response_json_schema=schema)
            result = client.models.generate_content(model=model, contents=prompt, config=config)
            if usage := getattr(result, "usage_metadata", None):
                tokens(getattr(usage, "prompt_token_count", None), getattr(usage, "candidates_token_count", None),
                       getattr(usage, "total_token_count", None))
            answer = result.text if result.candidates and result.candidates[0].finish_reason == "STOP" else None
        if not answer or not answer.strip() or key in answer:
            raise ProviderError(f"{NAMES[provider]} returned no complete, usable text. Try a shorter request.")
        return answer.strip()
