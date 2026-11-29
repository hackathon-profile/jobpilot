"""Deployable JobPilot API and static frontend host."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from .sources.ats import search_configured_boards

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT.parent / "web"
app = FastAPI(title="JobPilot API", version="1.0.0")
app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

@app.get("/config.js")
def public_config():
    # Only the public anon key is sent to the browser. Never expose service-role credentials.
    payload = {"supabaseUrl": os.environ.get("SUPABASE_URL", ""),
               "supabaseAnonKey": os.environ.get("SUPABASE_ANON_KEY", "")}
    return Response("window.JOBPILOT_CONFIG = " + json.dumps(payload) + ";",
                    media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})

@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "jobpilot"}

@app.get("/api/jobs")
def jobs(q: str = Query(default="", max_length=120),
         location: str = Query(default="", max_length=100),
         workplace: str = Query(default="", max_length=30)) -> dict[str, Any]:
    raw = os.environ.get("JOBPILOT_ATS_BOARDS", "").strip()
    if not raw:
        raise HTTPException(status_code=503, detail="Job sources are not configured. Add employer board IDs to JOBPILOT_ATS_BOARDS.")
    try:
        config = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Server job-source configuration is invalid.") from exc
    if not isinstance(config, dict) or set(config) - {"greenhouse", "lever", "ashby"}:
        raise HTTPException(status_code=500, detail="Server job-source configuration is invalid.")
    if any(not isinstance(v, list) or len(v) > 10 or any(not isinstance(x, str) for x in v) for v in config.values()):
        raise HTTPException(status_code=500, detail="Server job-source configuration is invalid.")
    result = search_configured_boards(config)
    needle, place, mode = q.casefold().strip(), location.casefold().strip(), workplace.casefold().strip()
    result["jobs"] = [j for j in result.get("jobs", [])
        if (not needle or needle in " ".join(str(j.get(k) or "") for k in ("title","description","company_board","location")).casefold())
        and (not place or place in str(j.get("location") or "").casefold())
        and (not mode or mode in str(j.get("workplace_type") or "").casefold())]
    result["filters"] = {"q": q, "location": location, "workplace": workplace}
    result["scope"] = "Configured employer boards only; not a global job index."
    return result

@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    candidate = (WEB / path).resolve()
    if path and candidate.is_file() and WEB.resolve() in candidate.parents:
        return FileResponse(candidate)
    return FileResponse(WEB / "index.html")
