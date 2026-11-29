"""SQLite store for runs, per-listing decisions, applications and approvals (stdlib, thread-safe)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, user_id TEXT, started TEXT, finished TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, job_id TEXT, title TEXT,
  company TEXT, url TEXT, score INTEGER, action TEXT, code TEXT, reasons TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, job_id TEXT, ref TEXT,
  status TEXT, verified INTEGER, approved_by TEXT, cover_source TEXT, detail TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS approvals(req_id TEXT PRIMARY KEY, run_id TEXT, job_id TEXT, status TEXT,
  requested TEXT, resolved TEXT, resolved_by TEXT, context TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    def _exec(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def start_run(self, run_id, user_id):
        self._exec("INSERT INTO runs VALUES(?,?,?,?,?)", (run_id, user_id, _now(), None, "running"))

    def finish_run(self, run_id, status):
        self._exec("UPDATE runs SET finished=?, status=? WHERE run_id=?", (_now(), status, run_id))

    def add_decision(self, run_id, listing, decision, stage_code=None, reasons=None):
        self._exec("INSERT INTO decisions(run_id,job_id,title,company,url,score,action,code,reasons,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (run_id, listing.job_id, listing.title, listing.company, listing.url, decision.score, decision.action,
                    stage_code or decision.code, json.dumps(reasons if reasons is not None else decision.reasons), _now()))

    def add_application(self, run_id, job_id, status, ref=None, verified=False, approved_by=None, cover_source=None, detail=""):
        self._exec("INSERT INTO applications(run_id,job_id,ref,status,verified,approved_by,cover_source,detail,ts) VALUES(?,?,?,?,?,?,?,?,?)",
                   (run_id, job_id, ref, status, int(bool(verified)), approved_by, cover_source, detail[:500], _now()))

    def add_approval(self, req_id, run_id, job_id, context):
        self._exec("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?)",
                   (req_id, run_id, job_id, "pending", _now(), None, None, json.dumps(context, default=str)))

    def resolve_approval(self, req_id, status, by):
        self._exec("UPDATE approvals SET status=?, resolved=?, resolved_by=? WHERE req_id=? AND status='pending'",
                   (status, _now(), by, req_id))

    def decisions(self, run_id):
        rows = self._all("SELECT * FROM decisions WHERE run_id=? ORDER BY id", (run_id,))
        for r in rows:
            r["reasons"] = json.loads(r["reasons"])
        return rows

    def applications(self, run_id=None):
        if run_id:
            return self._all("SELECT * FROM applications WHERE run_id=? ORDER BY id", (run_id,))
        return self._all("SELECT * FROM applications ORDER BY id")

    def approvals(self, run_id=None):
        q = "SELECT * FROM approvals" + (" WHERE run_id=?" if run_id else "") + " ORDER BY requested"
        return self._all(q, (run_id,) if run_id else ())

    def runs(self):
        return self._all("SELECT * FROM runs ORDER BY started DESC")

    def close(self):
        with self._lock:
            self._db.close()
