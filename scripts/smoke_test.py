#!/usr/bin/env python3
"""Post-deploy smoke checks. Prints statuses only; never prints configuration values."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("JOBPILOT_BASE_URL", "").rstrip("/")
if not BASE.startswith("https://"):
    raise SystemExit("Set JOBPILOT_BASE_URL to the deployed HTTPS URL (no trailing slash).")


def request(path: str, *, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read(1_000_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(1_000_000)


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(("PASS" if ok else "FAIL") + "  " + name + ((" — " + detail) if detail else ""))
    return ok


checks = []
status, raw = request("/api/health")
try:
    health = json.loads(raw)
except ValueError:
    health = {}
checks.append(check("health endpoint", status == 200 and health.get("status") == "ok", f"HTTP {status}"))

status, raw = request("/")
checks.append(check("homepage", status == 200 and b"JobPilot" in raw, f"HTTP {status}"))

status, raw = request("/assets/app.js")
checks.append(check("frontend JavaScript asset", status == 200 and b"generateCoverLetter" in raw, f"HTTP {status}"))

status, raw = request("/config.js")
config_text = raw.decode("utf-8", "replace")
checks.append(check(
    "public runtime config",
    status == 200 and "supabaseUrl" in config_text and "supabaseAnonKey" in config_text
    and "SUPABASE_SERVICE_ROLE_KEY" not in config_text
    and (not os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_SERVICE_ROLE_KEY"] not in config_text),
    f"HTTP {status}; service-role name absent",
))

status, raw = request("/favicon.svg")
checks.append(check("favicon", status == 200 and b"<svg" in raw, f"HTTP {status}"))

status, raw = request("/openapi.json")
try:
    schema = json.loads(raw)
except ValueError:
    schema = {}
paths = schema.get("paths", {})
checks.append(check(
    "API schema",
    status == 200 and "/api/jobs" in paths and "/api/ai/cover-letter" in paths and "/api/ai/parse-resume" in paths,
    f"HTTP {status}",
))

status, _ = request(
    "/api/ai/cover-letter",
    method="POST",
    body={"job_title": "Smoke test role"},
)
checks.append(check("AI cover-letter endpoint rejects unauthenticated calls", status == 401, f"HTTP {status}"))

status, _ = request("/api/ai/parse-resume", method="POST", body={"resume_path": "not-a-valid-user/path.pdf"})
checks.append(check("AI resume endpoint rejects unauthenticated calls", status == 401, f"HTTP {status}"))

if not all(checks):
    sys.exit(1)
print("All public deployment smoke checks passed.")
