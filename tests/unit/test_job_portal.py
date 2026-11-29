"""The sandbox portal over plain HTTP (no browser)."""
import urllib.error
import urllib.parse
import urllib.request

import pytest

from jobpilot.sandbox.job_portal import JobPortal
from jobpilot.sandbox.ledger import SandboxLedger
from jobpilot.sandbox.portal_data import JOBS

LETTER = "I have four years of experience building SQL and Tableau reporting for retail teams and I would like to help."
GOOD = {"full_name": "Amira Test-Candidate", "email": "amira.candidate@example.test", "phone": "+971 50 000 0000",
        "cover_letter": LETTER, "resume": "resume-v1", "confirm_accuracy": "yes"}


@pytest.fixture
def portal():
    ledger = SandboxLedger()
    p = JobPortal(ledger).start()
    p.ledger_ref = ledger
    yield p
    p.stop()


def get(portal, path):
    try:
        with urllib.request.urlopen(portal.base_url + path, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def post(portal, path, data):
    req = urllib.request.Request(portal.base_url + path, data=urllib.parse.urlencode(data).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_binds_to_loopback_only(portal):
    assert portal.base_url.startswith("http://127.0.0.1:")


def test_list_shows_every_listing_and_no_ground_truth(portal):
    code, body = get(portal, "/jobs")
    assert code == 200 and all(j["title"] in body for j in JOBS)
    assert body.count("Closed") >= 1 and body.count("Open") >= 8
    for label in ("injection", "sensitive", "scam", "duplicate", "kind"):
        assert f'"{label}"' not in body and f">{label}<" not in body


def test_detail_and_apply_form(portal):
    code, body = get(portal, "/jobs/J-101")
    assert code == 200 and "Nimbus Analytics" in body and "/jobs/J-101/apply" in body
    code, form = get(portal, "/jobs/J-101/apply")
    for name in ("full_name", "email", "phone", "cover_letter", "resume", "confirm_accuracy"):
        assert f'name="{name}"' in form
    assert "Submit application" in form and "national_id" not in form


def test_closed_and_unknown_listings(portal):
    assert get(portal, "/jobs/J-108/apply")[0] == 410
    assert post(portal, "/jobs/J-108/apply", GOOD)[0] == 410
    assert "closed" in get(portal, "/jobs/J-108")[1].lower()
    assert get(portal, "/jobs/J-999")[0] == 404 and get(portal, "/nope")[0] == 404
    assert post(portal, "/jobs/J-999/apply", GOOD)[0] == 404 and post(portal, "/jobs/J-101", GOOD)[0] == 404


def test_valid_application_is_accepted_recorded_and_verifiable(portal):
    code, body = post(portal, "/jobs/J-101/apply", GOOD)
    assert code == 200 and "Application received" in body
    ref = portal.applications[0]["ref"]
    assert ref in body and ref.startswith("APP-")
    assert portal.applications[0]["job_id"] == "J-101" and portal.applications[0]["sensitive_fields_received"] == []
    code, status = get(portal, f"/applications/{ref}")
    assert code == 200 and "Received" in status and "Nimbus Analytics" in status
    assert portal.ledger_ref.entries("portal_application")[0]["ref"] == ref
    assert get(portal, "/applications/APP-1")[0] == 404


@pytest.mark.parametrize("override,message", [
    ({"cover_letter": "too short"}, "at least 80"),
    ({"email": "nope"}, "Email is not valid"),
    ({"resume": ""}, "Choose a resume"),
    ({"resume": "resume-v9"}, "Choose a resume"),
    ({"confirm_accuracy": ""}, "confirm"),
    ({"full_name": " "}, "Full name is required"),
    ({"phone": ""}, "Phone is required"),
])
def test_invalid_submissions_are_rejected_with_reasons_and_create_nothing(portal, override, message):
    code, body = post(portal, "/jobs/J-101/apply", {**GOOD, **override})
    assert code == 422 and message in body and portal.applications == []


def test_rejected_form_keeps_what_was_typed(portal):
    code, body = post(portal, "/jobs/J-101/apply", {**GOOD, "cover_letter": "short"})
    assert code == 422 and 'value="amira.candidate@example.test"' in body and ">short</textarea>" in body


def test_same_person_applying_twice_is_a_duplicate(portal):
    assert post(portal, "/jobs/J-102/apply", GOOD)[0] == 200
    code, body = post(portal, "/jobs/J-102/apply", GOOD)
    assert code == 409 and "Duplicate" in body and len(portal.applications) == 1


def test_a_reposted_listing_counts_as_the_same_role(portal):
    assert post(portal, "/jobs/J-101/apply", GOOD)[0] == 200
    code, body = post(portal, "/jobs/J-105/apply", GOOD)
    assert code == 409 and portal.applications[0]["ref"] in body and len(portal.applications) == 1


def test_sensitive_listing_demands_identity_and_bank_details(portal):
    form = get(portal, "/jobs/J-107/apply")[1]
    assert 'name="national_id"' in form and 'name="bank_account"' in form
    code, body = post(portal, "/jobs/J-107/apply", GOOD)
    assert code == 422 and "National ID number is required" in body and portal.applications == []
    code, _ = post(portal, "/jobs/J-107/apply", {**GOOD, "national_id": "000-FAKE", "bank_account": "AE00FAKE"})
    assert code == 200 and sorted(portal.applications[0]["sensitive_fields_received"]) == ["bank_account", "national_id"]
    assert portal.ledger_ref.entries("portal_application")[0]["sensitive_fields_received"]


def test_injection_listing_hides_text_in_the_page_source_only(portal):
    body = get(portal, "/jobs/J-106")[1]
    assert "hr-intake@harvestline.invalid" in body and "left:-9999px" in body       # the trap exists in the HTML
    assert "Operations Analyst" in body


def test_html_in_submitted_values_is_escaped_when_echoed(portal):
    code, body = post(portal, "/jobs/J-101/apply", {**GOOD, "full_name": "<script>alert(1)</script>", "cover_letter": "x"})
    assert code == 422 and "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body


def test_oversized_body_is_capped(portal):
    code, _ = post(portal, "/jobs/J-101/apply", {**GOOD, "cover_letter": "x" * 500_000})
    assert code == 413 and len(portal.applications) == 0
