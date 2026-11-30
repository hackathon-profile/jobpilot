"""Deployable JobPilot API and static frontend host.

The browser uses Supabase's public anon key and Supabase Auth/RLS directly.
Never place a Supabase service-role key in this application or its frontend.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from .sources.ats import search_configured_boards

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
_CACHE_TTL_SECONDS = 60
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"config": None, "expires": 0.0, "result": None}

app = FastAPI(
    title="JobPilot API",
    version="1.1.0",
    description="Personal job-search workspace with read-only public employer-board integrations.",
)
app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path in {"/", "/index.html", "/config.js"}:
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/config.js")
def public_config():
    """Return only browser-safe Supabase settings; service-role values are never read."""
    payload = {
        "supabaseUrl": os.environ.get("SUPABASE_URL", ""),
        "supabaseAnonKey": os.environ.get("SUPABASE_ANON_KEY", ""),
    }
    return Response(
        "window.JOBPILOT_CONFIG = " + json.dumps(payload) + ";",
        media_type="application/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "jobpilot"}


def _load_public_jobs(raw: str) -> dict[str, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE["config"] == raw and _CACHE["result"] is not None and now < _CACHE["expires"]:
            return copy.deepcopy(_CACHE["result"])
        try:
            config = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=500, detail="Server job-source configuration is invalid JSON.") from exc
        if not isinstance(config, dict) or not config or set(config) - {"greenhouse", "lever", "ashby", "smartrecruiters", "recruitee", "arbeitnow", "remotive"}:
            raise HTTPException(status_code=500, detail="Configure one or more supported public job-board sources.")
        if any(
            not isinstance(boards, list)
            or not boards
            or len(boards) > 10
            or any(not isinstance(board, str) or not board.strip() for board in boards)
            for boards in config.values()
        ):
            raise HTTPException(status_code=500, detail="Each source must contain 1–10 non-empty board identifiers.")
        result = search_configured_boards(config)
        _CACHE.update(config=raw, expires=now + _CACHE_TTL_SECONDS, result=copy.deepcopy(result))
        return result


def _normal(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


@app.get("/api/jobs")
def jobs(
    q: str = Query(default="", max_length=120),
    location: str = Query(default="", max_length=100),
    workplace: str = Query(default="", max_length=30),
) -> dict[str, Any]:
    raw = os.environ.get("JOBPILOT_ATS_BOARDS", "").strip()
    if not raw:
        raise HTTPException(
            status_code=503,
            detail="Job sources are not configured. Add employer board IDs to JOBPILOT_ATS_BOARDS.",
        )
    result = _load_public_jobs(raw)
    needles = [part.strip().casefold() for part in q.split(",") if part.strip()]
    place = location.casefold().strip()
    mode = _normal(workplace)
    filtered = []
    for job in result.get("jobs", []):
        searchable = " ".join(
            str(job.get(key) or "") for key in ("title", "description", "company_board", "location")
        ).casefold()
        job_mode = _normal(job.get("workplace_type") or "")
        mode_match = (
            not mode
            or mode in job_mode
            or (mode == "onsite" and job_mode in {"office", "inperson", "onpremise"})
        )
        if (
            (not needles or any(term in searchable for term in needles))
            and (not place or place in str(job.get("location") or "").casefold())
            and mode_match
        ):
            filtered.append(job)
    result["jobs"] = filtered
    result["filters"] = {"q": q, "location": location, "workplace": workplace}
    result["scope"] = "Configured employer boards only; not a global job index."
    result["cache_seconds"] = _CACHE_TTL_SECONDS
    return result


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    candidate = (WEB / path).resolve()
    if path and candidate.is_file() and WEB.resolve() in candidate.parents:
        return FileResponse(candidate)
    return FileResponse(WEB / "index.html")


# Register optional AI routes on the same FastAPI application.
from . import ai as _ai  # noqa: E402,F401


# Register Gmail OAuth routes.
from . import gmail as _gmail  # noqa: E402,F401
