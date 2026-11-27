"""Outbound network policy: exact-host allowlist, scheme check, no URL credentials."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)


@dataclass(frozen=True)
class EgressDecision:
    allowed: bool
    reason: str
    host: Optional[str] = None


def _host_allowed(host: str, allowlist) -> bool:
    for entry in allowlist:
        entry = entry.lower()
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


def check_url(url: str, allowlist) -> EgressDecision:
    try:
        parts = urlsplit(url.strip())
        _ = parts.port
    except ValueError:
        return EgressDecision(False, "unparseable_url")
    if parts.scheme.lower() not in ("http", "https"):
        return EgressDecision(False, "scheme_not_allowed")
    if parts.username or parts.password or "@" in parts.netloc:
        return EgressDecision(False, "credentials_in_url")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return EgressDecision(False, "no_host")
    if not _host_allowed(host, allowlist):
        return EgressDecision(False, "host_not_allowlisted", host)
    return EgressDecision(True, "ok", host)


def check_redirect_chain(urls, allowlist) -> EgressDecision:
    """Every hop of a redirect chain must pass, not just the first URL."""
    last = EgressDecision(True, "ok")
    for url in urls:
        last = check_url(url, allowlist)
        if not last.allowed:
            return last
    return last


def find_urls(obj):
    if isinstance(obj, str):
        yield from URL_RE.findall(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from find_urls(k)
            yield from find_urls(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from find_urls(v)
