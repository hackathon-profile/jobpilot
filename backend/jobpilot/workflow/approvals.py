"""Human approval for submitting an application.

The workflow asks; only a human decision (CLI prompt now, dashboard button later) can answer. A decision is just
a string stored here. The workflow turns an 'approve' into a one-time gateway grant bound to the exact page and
form values the human saw. Nothing the page or the model produces can call resolve().
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field


@dataclass
class ApprovalRequest:
    req_id: str
    job_id: str
    title: str
    company: str
    url: str
    form: list                 # [{name, value}] exactly as it will be submitted
    cover_source: str = ""
    score: int = 0
    decision: str = "pending"  # pending | approve | decline | expired
    decided_by: str = ""
    event: threading.Event = field(default_factory=threading.Event, repr=False)

    def summary(self) -> dict:
        return {"req_id": self.req_id, "job_id": self.job_id, "title": self.title, "company": self.company,
                "url": self.url, "form": self.form, "cover_source": self.cover_source, "score": self.score,
                "decision": self.decision}


class ApprovalBroker:
    """decider: optional callable(request)->'approve'|'decline' for CLI/tests. Without it, wait for resolve()."""

    def __init__(self, decider=None, timeout_s: float = 900.0, kill=None):
        self.decider, self.timeout_s, self.kill = decider, timeout_s, kill
        self._pending = {}
        self._lock = threading.Lock()

    def new_request(self, **kw) -> ApprovalRequest:
        return ApprovalRequest(req_id=uuid.uuid4().hex[:10], **kw)

    def pending(self) -> list:
        with self._lock:
            return [r.summary() for r in self._pending.values() if r.decision == "pending"]

    def resolve(self, req_id: str, decision: str, by: str) -> bool:
        if decision not in ("approve", "decline"):
            return False
        with self._lock:
            req = self._pending.get(req_id)
            if req is None or req.decision != "pending":
                return False
            req.decision, req.decided_by = decision, by
        req.event.set()
        return True

    def ask(self, req: ApprovalRequest) -> ApprovalRequest:
        if self.decider is not None:
            d = self.decider(req)
            req.decision = d if d in ("approve", "decline") else "decline"
            req.decided_by = "cli-decider"
            return req
        with self._lock:
            self._pending[req.req_id] = req
        end = time.time() + self.timeout_s
        while time.time() < end and not req.event.is_set():
            if self.kill is not None and self.kill.is_engaged():
                break
            req.event.wait(0.25)
        with self._lock:
            if req.decision == "pending":
                req.decision = "expired"
            self._pending.pop(req.req_id, None)
        return req
