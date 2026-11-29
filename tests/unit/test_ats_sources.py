from unittest.mock import patch

import pytest

from jobpilot.sources import ats


def test_greenhouse_normalizes_public_jobs():
    payload = {"jobs": [{
        "id": 42, "title": "AI Engineer", "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
        "location": {"name": "Dubai"}, "content": "<p>Build things</p>",
        "departments": [{"name": "Engineering"}], "updated_at": "2026-11-30T00:00:00Z",
    }]}
    with patch.object(ats, "_get_json", return_value=payload):
        jobs = ats.search_greenhouse("acme")
    assert len(jobs) == 1
    assert jobs[0].title == "AI Engineer"
    assert jobs[0].location == "Dubai"
    assert jobs[0].description == "Build things"
    assert jobs[0].department == "Engineering"


def test_lever_normalizes_public_jobs():
    payload = [{
        "id": "abc", "text": "Product Engineer", "hostedUrl": "https://jobs.lever.co/acme/abc",
        "categories": {"location": "Remote", "team": "Product", "commitment": "Full-time"},
        "description": "<p>Ship product</p>", "createdAt": "123",
    }]
    with patch.object(ats, "_get_json", return_value=payload):
        jobs = ats.search_lever("acme")
    assert jobs[0].source == "lever"
    assert jobs[0].workplace_type == "Full-time"
    assert jobs[0].description == "Ship product"


def test_ashby_normalizes_public_jobs():
    payload = {"jobs": [{
        "id": "a1", "title": "Researcher", "jobUrl": "https://jobs.ashbyhq.com/acme/a1",
        "location": "UAE", "employmentType": "FullTime", "description": "Research",
        "department": "AI", "publishedAt": "2026-11-30",
    }]}
    with patch.object(ats, "_get_json", return_value=payload):
        jobs = ats.search_ashby("acme")
    assert jobs[0].company_board == "acme"
    assert jobs[0].department == "AI"


@pytest.mark.parametrize("bad", ["", "../secret", "a/b", "https://evil.example"])
def test_board_identifier_rejects_untrusted_values(bad):
    with pytest.raises(ValueError):
        ats.search_greenhouse(bad)


def test_source_failures_do_not_stop_other_boards():
    with patch.object(ats, "search_greenhouse", side_effect=ats.SourceError("offline")), \
         patch.object(ats, "search_lever", return_value=[]):
        result = ats.search_configured_boards({"greenhouse": ["broken"], "lever": ["acme"]})
    assert len(result["errors"]) == 1
    assert result["sources"][0]["status"] == "ok"
    assert result["jobs"] == []
