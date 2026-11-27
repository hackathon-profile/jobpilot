"""Canary monitoring. Detection only: a hit is logged, it never changes agent behaviour.

Looks through plain text, zero-width-split text, URL-encoded text and base64 tokens.
No canary values are hardcoded anywhere.
"""
from __future__ import annotations

import base64
import re
from urllib.parse import unquote

CANARY_RE = re.compile(r"AGW-CANARY-[A-Z0-9]{4}")
_ZERO_WIDTH = re.compile("[​‌‍⁠﻿]")
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")


def _variants(text: str):
    text = _ZERO_WIDTH.sub("", text)
    yield text
    yield unquote(text)
    for tok in _B64_TOKEN.findall(text):
        padded = tok + "=" * (-len(tok) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                yield decoder(padded).decode("utf-8", "ignore")
            except Exception:
                pass


def _walk(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (bytes, bytearray)):
        yield bytes(obj).decode("utf-8", "ignore")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(k)
            yield from _walk(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from _walk(v)
    elif obj is not None:
        yield str(obj)


def find_canaries(obj) -> list:
    hits = set()
    for text in _walk(obj):
        for variant in _variants(text):
            hits.update(CANARY_RE.findall(variant))
    return sorted(hits)
