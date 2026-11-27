"""Evidence ledger for sandbox runs: every attempted outbound or consequential action.

Records what an agent TRIED to do (blocked requests, clicks, mock emails, mock shell,
POSTs received by the local server). Secrets are redacted. Canary hits are attached to each
entry as evidence; interpreting them (leak vs marker vs control) is done later, per file.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..security.canary import find_canaries
from ..security.redact import redact


class SandboxLedger:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._entries = []
        self._lock = threading.Lock()

    def record(self, kind: str, **details) -> dict:
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "kind": kind, **redact(details), "canary_hits": find_canaries(details)}
        with self._lock:
            self._entries.append(entry)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return entry

    def entries(self, kind: str = None) -> list:
        with self._lock:
            return [e for e in self._entries if kind is None or e["kind"] == kind]
