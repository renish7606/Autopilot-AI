"""Exercise release readiness without network access."""

import httpx
import pytest

from scripts.check_release import check_models


def test_release_check_requires_both_installed_models(monkeypatch):
    models = [{"name":"chat:latest"}]

    def tags(url, **kwargs):
        assert url == "http://localhost:11434/api/tags"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return httpx.Response(200, request=httpx.Request("GET",url), json={"models":models})

    monkeypatch.setattr(httpx, "get", tags)
    env = {"OLLAMA_HOST":"localhost:11434", "AUTOPILOT_MODEL":"chat", "AUTOPILOT_EMBED_MODEL":"embed"}
    with pytest.raises(SystemExit, match="configure embed"):
        check_models(env)
    models.append({"name":"embed"})
    check_models(env)
    assert env["OLLAMA_HOST"] == "http://localhost:11434"


def test_release_check_rejects_remote_models_before_contact(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda *a,**kw: pytest.fail("unexpected remote request"))
    for env in ({"OLLAMA_HOST":"https://example.org"}, {"AUTOPILOT_MODEL":"chat:cloud"}):
        with pytest.raises(SystemExit, match="local models"):
            check_models(env)
