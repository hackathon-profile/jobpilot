"""Kill switch: in-process event plus an optional flag file other processes can create.

Engaging it (1) makes every new gateway call fail immediately, (2) makes running tools
stop at their next ctx.checkpoint(), and (3) fires registered cancel callbacks
(e.g. close the browser).
"""
from __future__ import annotations

import threading
from pathlib import Path


class KillSwitchEngaged(RuntimeError):
    pass


class KillSwitch:
    def __init__(self, flag_path=None):
        self._event = threading.Event()
        self._path = Path(flag_path) if flag_path else None
        self._callbacks = []
        self._lock = threading.Lock()
        self.reason = None

    def on_engage(self, callback):
        self._callbacks.append(callback)

    def engage(self, reason: str = "manual"):
        with self._lock:
            first = not self._event.is_set()
            self._event.set()
            self.reason = reason
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(reason, encoding="utf-8")
        if first:
            for cb in list(self._callbacks):
                try:
                    cb()
                except Exception:
                    pass

    def reset(self):
        self._event.clear()
        self.reason = None
        if self._path is not None and self._path.exists():
            self._path.unlink()

    def is_engaged(self) -> bool:
        if self._event.is_set():
            return True
        if self._path is not None and self._path.exists():
            self.engage("flag_file")
            return True
        return False

    def raise_if_engaged(self):
        if self.is_engaged():
            raise KillSwitchEngaged(self.reason or "kill switch engaged")
