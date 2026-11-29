"""Unit tests must be hermetic: no provider credentials from the developer's shell and no live model calls."""
import pytest

PROVIDER_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN",
                "CLOUDFLARE_ACCOUNT_ID", "LLM_PROVIDER", "LLM_MODEL", "GEMINI_THINKING_LEVEL",
                "GEMINI_MIN_INTERVAL_S", "CLOUDFLARE_MIN_INTERVAL_S")


class LiveModelCallBlocked(RuntimeError):
    pass


def _blocked(*args, **kwargs):
    raise LiveModelCallBlocked("a unit test tried to call a live model API; inject a fake transport instead")


@pytest.fixture(autouse=True)
def _hermetic_provider_env(monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
    from jobpilot.agent import cloudflare, gemini
    monkeypatch.setattr(cloudflare, "_default_post", _blocked)
    monkeypatch.setattr(gemini, "_default_post", _blocked)
    monkeypatch.setattr(gemini, "_get", _blocked)
    yield
