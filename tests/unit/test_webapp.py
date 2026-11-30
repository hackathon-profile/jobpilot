from fastapi import HTTPException
from jobpilot import webapp


def test_webapp_health_and_public_config(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-anon")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "must-not-leak")
    assert webapp.health() == {"status": "ok", "service": "jobpilot"}
    response = webapp.public_config()
    assert "https://example.supabase.co" in response.body.decode()
    assert "public-anon" in response.body.decode()
    assert "must-not-leak" not in response.body.decode()


def test_webapp_jobs_requires_source_configuration(monkeypatch):
    monkeypatch.delenv("JOBPILOT_ATS_BOARDS", raising=False)
    try:
        webapp.jobs(q="", location="", workplace="")
    except HTTPException as exc:
        assert exc.status_code == 503
    else:
        raise AssertionError("missing board configuration must return 503")


def test_webapp_jobs_filters_real_adapter_results(monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"greenhouse":["sample"]}')
    sample = {
        "jobs": [
            {"title": "AI Automation Specialist", "description": "Python and AI", "company_board": "sample",
             "location": "Dubai, UAE", "workplace_type": "Hybrid", "apply_url": "https://boards.greenhouse.io/sample/jobs/1"},
            {"title": "Accountant", "description": "Finance", "company_board": "sample",
             "location": "London", "workplace_type": "On-site", "apply_url": "https://boards.greenhouse.io/sample/jobs/2"},
        ],
        "sources": [{"source": "greenhouse", "board": "sample", "status": "ok", "count": "2"}],
        "errors": [],
    }
    monkeypatch.setattr(webapp, "search_configured_boards", lambda config: sample.copy() | {"jobs": list(sample["jobs"])})
    result = webapp.jobs(q="automation", location="Dubai", workplace="hybrid")
    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "AI Automation Specialist"
    assert "not a global job index" in result["scope"]


def test_webapp_rejects_unsupported_source_configuration(monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"workday":["board"]}')
    try:
        webapp.jobs(q="", location="", workplace="")
    except HTTPException as exc:
        assert exc.status_code == 500
    else:
        raise AssertionError("unsupported source must fail closed")

def test_public_jobs_cache_and_normalizes_on_site_filter(monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"greenhouse":["cache-sample"]}')
    webapp._CACHE.update(config=None, expires=0, result=None)
    calls = []
    sample = {
        "jobs": [{"title": "Operations", "description": "", "company_board": "cache-sample",
                  "location": "Dubai", "workplace_type": "On-site",
                  "apply_url": "https://boards.greenhouse.io/cache-sample/jobs/3"}],
        "sources": [], "errors": []
    }
    def source(config):
        calls.append(config)
        return sample.copy() | {"jobs": list(sample["jobs"])}
    monkeypatch.setattr(webapp, "search_configured_boards", source)
    first = webapp.jobs(q="", location="", workplace="onsite")
    second = webapp.jobs(q="", location="", workplace="on-site")
    assert len(first["jobs"]) == 1
    assert len(second["jobs"]) == 1
    assert len(calls) == 1
    assert first["cache_seconds"] == 60


def test_public_jobs_rejects_empty_board_list(monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"greenhouse":[]}')
    webapp._CACHE.update(config=None, expires=0, result=None)
    try:
        webapp.jobs(q="", location="", workplace="")
    except HTTPException as exc:
        assert exc.status_code == 500
    else:
        raise AssertionError("empty board list must be rejected")
