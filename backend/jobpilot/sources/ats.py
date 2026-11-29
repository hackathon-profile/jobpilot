"""Read-only public job-board adapters for Greenhouse, Lever and Ashby.

These endpoints are company-specific public job boards, not global job indexes.
Configure board identifiers supplied by each employer. No login, form submission,
browser automation, or anti-bot bypass is performed here.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from html import unescape
from typing import Any

_TIMEOUT = 12
_MAX_BYTES = 2_000_000
_BOARD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")


class SourceError(RuntimeError):
    """A public source could not be queried or returned an invalid response."""


@dataclass(frozen=True)
class JobPosting:
    source: str
    source_id: str
    company_board: str
    title: str
    location: str
    workplace_type: str
    description: str
    apply_url: str
    published_at: str = ""
    department: str = ""

    @property
    def dedup_key(self) -> str:
        return self.apply_url.rstrip("/") or f"{self.source}:{self.source_id}"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _board(value: str) -> str:
    value = str(value or "").strip()
    if not _BOARD.fullmatch(value):
        raise ValueError("Invalid board identifier")
    return value


def _get_json(url: str) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "JobPilot/1.0 (public job board reader)", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as response:
            raw = response.read(_MAX_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SourceError(f"Public job source request failed: {type(exc).__name__}") from exc
    if len(raw) > _MAX_BYTES:
        raise SourceError("Public job source response exceeded size limit")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError("Public job source returned invalid JSON") from exc


def _text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("content") or value.get("text") or ""
    if not isinstance(value, str):
        return ""
    # Strip markup conservatively; this is display data, never instructions.
    value = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", value, flags=re.I | re.S)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", unescape(value)).strip()[:12000]


def _location(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("location") or "")
    return str(value or "")


def search_greenhouse(board: str) -> list[JobPosting]:
    """Fetch active postings from one Greenhouse board token."""
    board = _board(board)
    url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(board)}/jobs?content=true"
    payload = _get_json(url)
    rows = payload.get("jobs", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("Greenhouse response did not contain a jobs list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = str(row.get("id") or "")
        link = str(row.get("absolute_url") or "")
        if not job_id or not link.startswith("https://boards.greenhouse.io/"):
            continue
        out.append(JobPosting(
            "greenhouse", job_id, board, str(row.get("title") or ""),
            _location(row.get("location")), "", _text(row.get("content")), link,
            str(row.get("updated_at") or ""),
            ", ".join(str(x.get("name", "")) for x in row.get("departments", []) if isinstance(x, dict)),
        ))
    return out


def search_lever(board: str) -> list[JobPosting]:
    """Fetch active postings from one Lever site name."""
    board = _board(board)
    url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(board)}?mode=json"
    payload = _get_json(url)
    if not isinstance(payload, list):
        raise SourceError("Lever response did not contain a postings list")
    out = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        categories = row.get("categories") or {}
        link = str(row.get("hostedUrl") or "")
        if not link.startswith("https://jobs.lever.co/"):
            continue
        out.append(JobPosting(
            "lever", str(row.get("id") or ""), board, str(row.get("text") or ""),
            str(categories.get("location") or ""), str(categories.get("commitment") or ""),
            _text(row.get("description")), link, str(row.get("createdAt") or ""),
            str(categories.get("team") or ""),
        ))
    return out


def search_ashby(board: str) -> list[JobPosting]:
    """Fetch active postings from one Ashby job board name."""
    board = _board(board)
    url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(board)}"
    payload = _get_json(url)
    rows = payload.get("jobs", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("Ashby response did not contain a jobs list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        link = str(row.get("jobUrl") or "")
        if not link.startswith("https://jobs.ashbyhq.com/"):
            continue
        out.append(JobPosting(
            "ashby", str(row.get("id") or ""), board, str(row.get("title") or ""),
            str(row.get("location") or ""), str(row.get("employmentType") or ""),
            _text(row.get("description")), link, str(row.get("publishedAt") or ""),
            str(row.get("department") or ""),
        ))
    return out



def search_smartrecruiters(company: str) -> list[JobPosting]:
    """Fetch public SmartRecruiters postings for one company identifier."""
    company = _board(company)
    url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(company)}/postings?limit=100"
    payload = _get_json(url)
    rows = payload.get("content", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("SmartRecruiters response did not contain a postings list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = str(row.get("id") or "")
        if not job_id:
            continue
        loc = row.get("location") or {}
        location = ", ".join(str(loc.get(k) or "") for k in ("city", "region", "country")) if isinstance(loc, dict) else str(loc)
        apply_url = str(row.get("ref") or f"https://jobs.smartrecruiters.com/{company}/{job_id}")
        if not apply_url.startswith("https://"):
            continue
        department = row.get("department") or {}
        out.append(JobPosting(
            "smartrecruiters", job_id, company, str(row.get("name") or ""),
            location.strip(", "), "", _text((row.get("jobAd") or {}).get("sections", {}).get("jobDescription", {}).get("text", "")),
            apply_url, str(row.get("releasedDate") or ""),
            str(department.get("label") or "") if isinstance(department, dict) else str(department),
        ))
    return out


def search_recruitee(company: str) -> list[JobPosting]:
    """Fetch public Recruitee career-site offers for one company subdomain."""
    company = _board(company)
    payload = _get_json(f"https://{urllib.parse.quote(company)}.recruitee.com/api/offers")
    rows = payload.get("offers", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("Recruitee response did not contain an offers list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = str(row.get("id") or "")
        if not job_id:
            continue
        loc = row.get("location") or {}
        if isinstance(loc, dict):
            location = ", ".join(str(loc.get(k) or "") for k in ("city", "country")).strip(", ")
        else:
            location = str(loc)
        link = str(row.get("careers_url") or "")
        if not link.startswith("https://"):
            slug = str(row.get("slug") or "")
            link = f"https://{company}.recruitee.com/o/{urllib.parse.quote(slug)}" if slug else ""
        if not link.startswith("https://"):
            continue
        out.append(JobPosting(
            "recruitee", job_id, company, str(row.get("title") or ""),
            location, "", _text(row.get("description") or row.get("description_html") or ""),
            link, str(row.get("updated_at") or ""), str(row.get("department") or ""),
        ))
    return out


def search_arbeitnow(_: str = "all") -> list[JobPosting]:
    """Fetch public listings from the Arbeitnow job-board API (global feed)."""
    payload = _get_json("https://www.arbeitnow.com/api/job-board-api")
    rows = payload.get("data", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("Arbeitnow response did not contain a jobs list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = str(row.get("slug") or row.get("id") or "")
        link = str(row.get("url") or "")
        if not job_id or not link.startswith("https://"):
            continue
        tags = row.get("tags") or []
        out.append(JobPosting(
            "arbeitnow", job_id, "global", str(row.get("title") or ""),
            str(row.get("location") or ""), "Remote" if row.get("remote") else "",
            _text(row.get("description") or ""), link, str(row.get("created_at") or ""),
            ", ".join(str(x) for x in tags[:8]) if isinstance(tags, list) else "",
        ))
    return out


def search_remotive(_: str = "all") -> list[JobPosting]:
    """Fetch public remote listings from Remotive (global remote feed)."""
    payload = _get_json("https://remotive.com/api/remote-jobs?limit=100")
    rows = payload.get("jobs", []) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError("Remotive response did not contain a jobs list")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = str(row.get("id") or "")
        link = str(row.get("url") or "")
        if not job_id or not link.startswith("https://"):
            continue
        out.append(JobPosting(
            "remotive", job_id, str(row.get("company_name") or "Remotive"),
            str(row.get("title") or ""), str(row.get("candidate_required_location") or "Remote"),
            "Remote", _text(row.get("description") or ""), link,
            str(row.get("publication_date") or ""), str(row.get("category") or ""),
        ))
    return out


def search_configured_boards(config: dict[str, list[str]]) -> dict[str, Any]:
    """Query configured boards independently; one failing employer won't stop others."""
    adapters = {
        "greenhouse": search_greenhouse,
        "lever": search_lever,
        "ashby": search_ashby,
        "smartrecruiters": search_smartrecruiters,
        "recruitee": search_recruitee,
        "arbeitnow": search_arbeitnow,
        "remotive": search_remotive,
    }
    jobs: list[JobPosting] = []
    sources: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()
    for source, boards in config.items():
        adapter = adapters.get(source)
        if adapter is None:
            errors.append({"source": str(source), "error": "unsupported_source"})
            continue
        for board in boards:
            try:
                found = adapter(board)
                sources.append({"source": source, "board": board, "status": "ok", "count": str(len(found))})
                for job in found:
                    key = job.dedup_key.lower()
                    if key not in seen:
                        seen.add(key)
                        jobs.append(job)
            except (ValueError, SourceError) as exc:
                errors.append({"source": source, "board": str(board), "error": str(exc)})
    return {
        "jobs": [job.to_dict() for job in jobs],
        "sources": sources,
        "errors": errors,
        "coverage_note": "Results combine configured employer boards with public job feeds; coverage is not exhaustive and depends on each provider.",
    }
