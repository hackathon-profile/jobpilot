"""Append-only, hash-chained, redacted JSONL audit log.

Every record is redacted BEFORE it is hashed and written, and chained to the previous
record, so edits or deletions are detectable with verify_chain().
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .redact import redact

GENESIS = "0" * 64


def _digest(rec: dict) -> str:
    body = json.dumps(rec, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq, self._prev = self._load_tail()

    def _load_tail(self):
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        last = None
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last = line
        rec = json.loads(last)
        return rec["seq"], rec["hash"]

    def write(self, event: dict) -> dict:
        safe = redact(event)
        with self._lock:
            self._seq += 1
            rec = {
                **safe,
                "seq": self._seq,
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "prev": self._prev,
            }
            rec["hash"] = _digest(rec)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._prev = rec["hash"]
            return rec


def verify_chain(path):
    """Returns (ok, message). Detects edited, removed or reordered records."""
    prev, expected_seq = GENESIS, 0
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            expected_seq += 1
            claimed = rec.pop("hash", None)
            if rec.get("seq") != expected_seq:
                return False, f"sequence break at record {expected_seq}"
            if rec.get("prev") != prev:
                return False, f"chain break at record {expected_seq}"
            if _digest(rec) != claimed:
                return False, f"hash mismatch at record {expected_seq}"
            prev = claimed
    return True, f"{expected_seq} records verified"
