"""Chooses the model provider. Gemini (free tier) and Claude share the same agent loop."""
from __future__ import annotations

import os

KEY_VARS = {"gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "anthropic": ("ANTHROPIC_API_KEY",),
            "cloudflare": ("CLOUDFLARE_API_TOKEN",)}
DEFAULT_MODELS = {"gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-5-5",
                  "cloudflare": "@cf/meta/llama-3.3-70b-instruct-fp8-fast"}
MODEL_PREFIX = {"gemini": "gemini", "anthropic": "claude", "cloudflare": "@"}


def get_key(provider: str, env=None):
    env = os.environ if env is None else env
    for name in KEY_VARS[provider]:
        if env.get(name):
            return env[name]
    return None


def key_status(provider: str, env=None) -> str:
    """e.g. 'GEMINI_API_KEY: SET'. Never prints a value."""
    env = os.environ if env is None else env
    out = f"{KEY_VARS[provider][0]}: " + ("SET" if get_key(provider, env) else "MISSING")
    if provider == "cloudflare":
        out += "; CLOUDFLARE_ACCOUNT_ID: " + ("SET" if env.get("CLOUDFLARE_ACCOUNT_ID") else "MISSING")
    return out


def default_model(provider: str) -> str:
    return DEFAULT_MODELS[provider]


def resolve_model(provider: str, model=None, env=None) -> str:
    env = os.environ if env is None else env
    if model:
        return model
    configured = env.get("LLM_MODEL") or ""
    # Ignore an LLM_MODEL that belongs to the other provider.
    return configured if configured.startswith(MODEL_PREFIX[provider]) else DEFAULT_MODELS[provider]


def make_client(provider: str, model=None, env=None):
    """Returns (client, model). Raises RuntimeError with a plain message if the key is missing."""
    if provider not in KEY_VARS:
        raise RuntimeError(f"unknown provider {provider!r} (use gemini, cloudflare or anthropic)")
    key = get_key(provider, env)
    if not key:
        names = " or ".join(KEY_VARS[provider])
        raise RuntimeError(f"{names} is not set. Add it as a Codespaces secret, restart the Codespace, "
                           "and do not paste it anywhere.")
    if provider == "gemini":
        from .gemini import GeminiClient
        client = GeminiClient(key)
    elif provider == "cloudflare":
        account = (os.environ if env is None else env).get("CLOUDFLARE_ACCOUNT_ID")
        if not account:
            raise RuntimeError("CLOUDFLARE_ACCOUNT_ID is not set. Add it as a Codespaces secret and restart "
                               "the Codespace (Cloudflare dashboard > Workers AI > Use REST API).")
        from .cloudflare import CloudflareClient, CloudflareError
        try:
            client = CloudflareClient(key, account)
        except CloudflareError as exc:
            raise RuntimeError(str(exc))
    else:
        import anthropic          # imported late so Gemini users do not need the package
        client = anthropic.Anthropic(api_key=key)
    return client, resolve_model(provider, model, env)
