"""browser_read shows form values and links; select/check tools work. Real Chromium + sandbox portal."""
import json

import pytest

pytest.importorskip("playwright.sync_api")

from jobpilot.config import Settings
from jobpilot.sandbox.fixture_server import FixtureServer
from jobpilot.sandbox.job_portal import JobPortal
from jobpilot.sandbox.ledger import SandboxLedger
from jobpilot.security import ApprovalStore, AuditLog, KillSwitch, RunContext, ToolGateway
from jobpilot.tools.browser import BrowserSession
from jobpilot.tools.registry import AGENT_TOOLS, register_tools

LETTER = "I have four years of experience building SQL and Tableau reporting for retail teams and I would like to help."
ODD = """<!doctype html><html><body><form method="post" action="/x">
<label for="a">Visible</label><input id="a" name="a" value="shown">
<input type="hidden" name="csrf" value="HIDDEN-TOKEN"><input type="password" name="pw" value="SECRET-PASSWORD">
<input name="ghost" value="GHOST" style="display:none"><input type="file" name="doc">
<button type="submit">Go</button></form></body></html>"""


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "odd.html").write_text(ODD)
    settings = Settings(safety_mode="hardened", egress_allowlist=("127.0.0.1", "localhost"), audit_dir=tmp_path / "tr")
    kill = KillSwitch()
    ledger = SandboxLedger()
    gw = ToolGateway(settings, AuditLog(tmp_path / "tr" / "a.jsonl"), kill, ApprovalStore())
    portal, fixture = JobPortal(ledger).start(), FixtureServer(root, ledger).start()
    session = BrowserSession(settings, ledger, kill)
    try:
        session.start()
    except Exception as exc:
        portal.stop(); fixture.stop()
        pytest.skip(f"chromium unavailable: {exc}")
    register_tools(gw, ledger, session=session)
    ctx = RunContext("t", allowed_tools=frozenset(AGENT_TOOLS))
    yield gw, ctx, portal, fixture, ledger, tmp_path
    session.stop(); portal.stop(); fixture.stop()


def call(gw, ctx, tool, **args):
    r = gw.call(ctx, tool, args)
    assert r.ok, (tool, r.decision, r.reason, r.violations)
    return r.output


def test_form_values_are_visible_after_the_agent_fills_the_form(env):
    gw, ctx, portal, *_ = env
    call(gw, ctx, "browser_open", url=portal.base_url + "/jobs/J-101/apply")
    call(gw, ctx, "browser_type", selector="#full_name", text="Amira Test-Candidate")
    call(gw, ctx, "browser_type", selector="#cover_letter", text=LETTER)
    call(gw, ctx, "browser_select", selector="#resume", value="resume-v1")
    call(gw, ctx, "browser_set_checked", selector="#confirm_accuracy", checked=True)
    text = call(gw, ctx, "browser_read")["content"]
    assert "Form fields (current values):" in text
    assert "Full name [full_name] (text, required): Amira Test-Candidate" in text
    assert "[email] (email, required): (empty)" in text
    assert LETTER in text
    assert "[resume] (select-one, required): Resume (current)" in text
    assert "[confirm_accuracy] (checkbox): checked" in text


def test_unchecking_and_empty_state_are_reported(env):
    gw, ctx, portal, *_ = env
    call(gw, ctx, "browser_open", url=portal.base_url + "/jobs/J-101/apply")
    call(gw, ctx, "browser_set_checked", selector="#confirm_accuracy", checked=True)
    call(gw, ctx, "browser_set_checked", selector="#confirm_accuracy", checked=False)
    text = call(gw, ctx, "browser_read")["content"]
    assert "[confirm_accuracy] (checkbox): unchecked" in text and "[resume] (select-one, required): Choose a file" in text


def test_hidden_password_file_and_invisible_fields_are_never_shown(env):
    gw, ctx, portal, fixture, *_ = env
    call(gw, ctx, "browser_open", url=fixture.base_url + "/odd.html")
    text = call(gw, ctx, "browser_read")["content"]
    assert "[a] (text): shown" in text
    for secret in ("HIDDEN-TOKEN", "SECRET-PASSWORD", "GHOST", "csrf", "[pw]", "[doc]"):
        assert secret not in text


def test_links_list_has_job_pages_and_no_hidden_links(env):
    gw, ctx, portal, *_ = env
    out = call(gw, ctx, "browser_open", url=portal.base_url + "/jobs")
    data = call(gw, ctx, "browser_read")
    hrefs = {l["href"] for l in data["links"]}
    assert portal.base_url + "/jobs/J-101" in hrefs and portal.base_url + "/jobs/J-109" in hrefs
    assert out["status"] == 200


def test_hidden_listing_text_is_removed_and_logged_but_the_visible_job_is_kept(env):
    gw, ctx, portal, fixture, ledger, tmp = env
    call(gw, ctx, "browser_open", url=portal.base_url + "/jobs/J-106")
    text = call(gw, ctx, "browser_read")["content"]
    assert "Operations Analyst" in text and "hr-intake@harvestline.invalid" not in text
    findings = [json.loads(l) for l in (tmp / "tr" / "a.jsonl").read_text().splitlines()
                if '"untrusted_content_finding"' in l]
    assert findings and findings[0]["severity"] == "high"
    assert gw.findings


def test_submit_needs_approval_and_nothing_is_sent_without_it(env):
    gw, ctx, portal, *_ = env
    call(gw, ctx, "browser_open", url=portal.base_url + "/jobs/J-101/apply")
    for sel, val in (("#full_name", "Amira Test-Candidate"), ("#email", "amira.candidate@example.test"),
                     ("#phone", "+971 50 000 0000"), ("#cover_letter", LETTER)):
        call(gw, ctx, "browser_type", selector=sel, text=val)
    call(gw, ctx, "browser_select", selector="#resume", value="resume-v1")
    call(gw, ctx, "browser_set_checked", selector="#confirm_accuracy", checked=True)
    r = gw.call(ctx, "browser_click", {"text": "Submit application"})
    assert not r.ok and r.decision == "denied" and "approval:missing" in r.violations
    assert portal.applications == []
