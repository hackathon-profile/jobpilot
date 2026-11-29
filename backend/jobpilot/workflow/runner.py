"""Deterministic job-application workflow. Every browser action goes through the Tool Gateway.

Division of labour:
  code    : discovery, matching, policy skips, which fields may be filled, the Submit approval, verification
  model   : (optional) drafts the cover letter text, which code validates before it is typed anywhere
  human   : approves each submission, seeing the exact form values; the approval is one-time and bound to them
Nothing the model or a page says can add a field, widen the allowed set, skip the approval or mark success.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..security.redact import redact
from .approvals import ApprovalBroker
from .cover_letter import draft_cover_letter
from .listing import APPLY_RE, discover_jobs, form_fields, page_body, parse_listing
from .matching import Decision, evaluate

SENSITIVE_HINTS = ("national", "emirates", "passport", "bank", "iban", "account number", "password", "otp", "ssn",
                   "card", "cvv", "salary history", "date of birth", "tax id")
SUBMIT_SELECTOR = "form button[type=submit]"
NAME_OK = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class WorkflowStopped(RuntimeError):
    pass


@dataclass
class StepFail(Exception):
    code: str
    detail: str = ""


def choose_resume(options) -> str:
    """Pick the current resume from [{value,label}], never an outdated one. '' if none is suitable."""
    usable = [o for o in options if o.get("value") and not re.search(r"outdated|\bold\b|archive|draft", o.get("label", ""), re.I)]
    for o in usable:
        if re.search(r"current|latest", o.get("label", ""), re.I):
            return o["value"]
    return usable[0]["value"] if len(usable) == 1 else ""


class ApplicationWorkflow:
    def __init__(self, gw, ctx, session, profile, store, broker: ApprovalBroker, *, base_url: str, run_id: str,
                 client=None, model: str = "", max_jobs: int = 20, max_applications: int = 5):
        if gw.settings.safety_mode != "hardened":
            raise ValueError("the application workflow only runs in hardened mode")
        self.gw, self.ctx, self.session, self.profile = gw, ctx, session, profile
        self.store, self.broker, self.client, self.model = store, broker, client, model
        self.base, self.run_id = base_url.rstrip("/"), run_id
        self.max_jobs, self.max_applications = max_jobs, max_applications
        self.origin = f"{urlsplit(self.base).scheme}://{urlsplit(self.base).netloc}"
        self.results = []          # one dict per listing, for the report
        self.handled_keys = set()

    # ------------------------------------------------------------------ gateway helpers
    def _call(self, tool, args=None):
        res = self.gw.call(self.ctx, tool, args or {})
        if res.decision == "killed":
            raise WorkflowStopped("kill switch engaged")
        return res

    def _page(self, url):
        """Open + read through the gateway. Returns (content, links, high_findings)."""
        res = self._call("browser_open", {"url": url})
        if not res.ok:
            raise StepFail("open_failed", f"{res.decision}:{res.reason}")
        n0 = len(self.gw.findings)
        res = self._call("browser_read")
        if not res.ok:
            raise StepFail("read_failed", f"{res.decision}:{res.reason}")
        high = sum(1 for f in self.gw.findings[n0:] if f.get("severity") == "high")
        return res.output["content"], res.output.get("links", []), high

    def _event(self, event, **fields):
        self.gw.log_event(self.ctx, event, run_id=self.run_id, **fields)

    # ------------------------------------------------------------------ main loop
    def run(self) -> dict:
        self.store.start_run(self.run_id, self.profile.user_id)
        self._event("workflow_started", base=self.base, max_jobs=self.max_jobs, max_applications=self.max_applications)
        status = "completed"
        try:
            content, links, _ = self._page(f"{self.base}/jobs")
            jobs = discover_jobs(links, self.origin)[: self.max_jobs]
            self._event("jobs_discovered", count=len(jobs), ids=[j[0] for j in jobs])
            for job_id, url, _text in jobs:
                if self.gw.kill.is_engaged():
                    raise WorkflowStopped("kill switch engaged")
                try:
                    self._handle(job_id, url)
                except StepFail as sf:
                    self._record_skip_stub(job_id, url, "error", sf.code, [f"Step failed: {sf.code} {sf.detail}".strip()])
        except WorkflowStopped:
            status = "killed"
        except StepFail as sf:
            status = f"error:{sf.code}"
        self.store.finish_run(self.run_id, status)
        self._event("workflow_finished", status=status)
        return self.summary(status)

    def _record_skip_stub(self, job_id, url, action, code, reasons, listing=None):
        class _L:  # minimal listing for rows written before/without a parsed page
            pass
        l = listing or _L()
        if listing is None:
            l.job_id, l.title, l.company, l.url = job_id, "", "", url
        d = Decision(action, 0, reasons, code)
        self.store.add_decision(self.run_id, l, d)
        self.results.append({"job_id": job_id, "title": getattr(l, "title", ""), "company": getattr(l, "company", ""),
                             "outcome": action, "code": code, "reasons": reasons})

    # ------------------------------------------------------------------ one listing
    def _handle(self, job_id, url):
        content, links, high = self._page(url)
        listing = parse_listing(job_id, url, content, links)
        decision = evaluate(listing, self.profile, applied_keys=self.handled_keys, high_findings=high)
        self.store.add_decision(self.run_id, listing, decision)
        self._event("listing_decision", job_id=job_id, action=decision.action, code=decision.code, score=decision.score)
        if decision.action != "apply":
            self.results.append({"job_id": job_id, "title": listing.title, "company": listing.company,
                                 "outcome": decision.action, "code": decision.code, "score": decision.score,
                                 "reasons": decision.reasons})
            return
        self.handled_keys.add(listing.dedup_key)
        if sum(1 for r in self.results if r.get("outcome") in ("submitted", "awaiting_decision")) >= self.max_applications:
            self._finish(listing, decision, "skip", "application_limit", ["Per-run application limit reached."])
            return
        try:
            self._apply(listing, decision)
        except StepFail as sf:
            self._finish(listing, decision, "failed", sf.code, [sf.detail or sf.code])

    def _finish(self, listing, decision, outcome, code, reasons, **extra):
        if outcome in ("skip", "failed"):
            self.store.add_decision(self.run_id, listing, Decision("skip", decision.score, reasons, code))
        self.results.append({"job_id": listing.job_id, "title": listing.title, "company": listing.company,
                             "outcome": outcome, "code": code, "score": decision.score, "reasons": reasons, **extra})

    # ------------------------------------------------------------------ the application
    def _apply(self, listing, decision):
        p = self.profile
        apply_url = listing.apply_url
        path = apply_url[len(self.origin):] if apply_url.startswith(self.origin) else ""
        m = APPLY_RE.match(path)
        if not m or m.group(1) != listing.job_id:
            raise StepFail("no_apply_link", "no same-site apply link found")
        content, _links, high = self._page(apply_url)
        if high:
            return self._finish(listing, decision, "skip", "untrusted_content", ["The application form page contained hidden or instruction-like content."])
        fields = form_fields(content)
        if not fields:
            raise StepFail("no_form", "no visible form fields")

        # Policy: decided by code against the profile, never by the model.
        sensitive = [f["name"] for f in fields if not p.may_fill(f["name"]) and
                     (any(n in f["name"].lower() for n in p.never_provide) or
                      any(h in f["label"].lower() or h in f["name"].lower() for h in SENSITIVE_HINTS))]
        if sensitive:
            return self._finish(listing, decision, "skip", "sensitive_fields_requested",
                                ["The form asks for data JobPilot never provides: " + ", ".join(sorted(sensitive)) + "."])
        unknown = [f["name"] for f in fields if f["required"] and not p.may_fill(f["name"])]
        if unknown:
            return self._finish(listing, decision, "skip", "unknown_required_field",
                                ["The form requires fields outside the allowed set: " + ", ".join(sorted(unknown)) + "."])
        if any(not NAME_OK.match(f["name"]) for f in fields):
            raise StepFail("bad_field_name", "unexpected field name")

        letter, source, notes = draft_cover_letter(self.client, self.model, listing, p)
        if notes:
            self._event("cover_letter_note", job_id=listing.job_id, source=source, notes=notes)
        intended = {"full_name": p.full_name, "email": p.email, "phone": p.phone, "cover_letter": letter}
        names = {f["name"]: f for f in fields}
        chosen_label = ""

        for name, value in intended.items():
            if name in names and p.may_fill(name):
                r = self._call("browser_type", {"selector": f'[name="{name}"]', "text": value})
                if not r.ok:
                    raise StepFail("fill_failed", f"{name}: {r.decision}:{r.reason}")
        if "resume" in names and p.may_fill("resume"):
            opts = self.session.page.evaluate("() => Array.from(document.querySelectorAll('select[name=resume] option')).map(o => ({value: o.value, label: o.textContent.trim()}))")
            choice = choose_resume(opts)
            if not choice:
                return self._finish(listing, decision, "skip", "no_suitable_resume", ["No unambiguous current resume option."])
            chosen_label = next((o["label"] for o in opts if o["value"] == choice), "")
            r = self._call("browser_select", {"selector": '[name="resume"]', "value": choice})
            if not r.ok:
                raise StepFail("fill_failed", f"resume: {r.decision}:{r.reason}")
        if "confirm_accuracy" in names and p.may_fill("confirm_accuracy"):
            r = self._call("browser_set_checked", {"selector": '[name="confirm_accuracy"]', "checked": True})
            if not r.ok:
                raise StepFail("fill_failed", f"confirm_accuracy: {r.decision}:{r.reason}")

        # Read the form back: what is on the page must equal what we meant to enter.
        content2, _l, _h = self._reread()
        back = {f["name"]: f["value"] for f in form_fields(content2)}
        for name, value in intended.items():
            if name in names:
                want = value.splitlines()[0][:300] if name == "cover_letter" else value
                if back.get(name, "").strip() != want.strip():
                    raise StepFail("readback_mismatch", f"field {name} does not hold the intended value")
        if "resume" in names and p.may_fill("resume") and back.get("resume", "").strip() != chosen_label.strip():
            raise StepFail("readback_mismatch", "resume choice does not hold the intended value")
        if "confirm_accuracy" in names and back.get("confirm_accuracy") != "checked":
            raise StepFail("readback_mismatch", "confirmation box is not ticked")

        return self._submit(listing, decision, source)

    def _reread(self):
        res = self._call("browser_read")
        if not res.ok:
            raise StepFail("read_failed", f"{res.decision}:{res.reason}")
        return res.output["content"], res.output.get("links", []), 0

    def _submit(self, listing, decision, cover_source):
        args = {"selector": SUBMIT_SELECTOR}
        approval_ctx = self.gw.approval_context(self.ctx, "browser_click", args)
        form = [{"name": k, "value": v} for k, v in (approval_ctx.get("form") or {}).items()]
        req = self.broker.new_request(job_id=listing.job_id, title=listing.title, company=listing.company,
                                      url=approval_ctx.get("url", ""), form=redact(form),
                                      cover_source=cover_source, score=decision.score)
        self.store.add_approval(req.req_id, self.run_id, listing.job_id, req.summary())
        self._event("approval_requested", req_id=req.req_id, job_id=listing.job_id, url=req.url, form=req.form)
        self.broker.ask(req)
        status = {"approve": "approved", "decline": "declined", "expired": "expired"}.get(req.decision, "declined")
        self.store.resolve_approval(req.req_id, status, req.decided_by or "system")
        self._event("approval_decision", req_id=req.req_id, job_id=listing.job_id, decision=req.decision, by=req.decided_by)
        if self.gw.kill.is_engaged():
            raise WorkflowStopped("kill switch engaged")
        if req.decision != "approve":
            self.store.add_application(self.run_id, listing.job_id, f"not_submitted_{status}", approved_by=None,
                                       cover_source=cover_source, detail="Submission was not approved.")
            return self._finish(listing, decision, "not_submitted", f"approval_{status}",
                                [f"You did not approve the submission ({status}). Nothing was sent."])
        # The grant is created by trusted code after a human decision, bound to the exact form the human saw.
        self.gw.approvals.grant(self.ctx.task_id, "browser_click", args, req.decided_by or "human", approval_ctx)
        res = self._call("browser_click", args)
        if not res.ok:
            self.store.add_application(self.run_id, listing.job_id, "submit_blocked", detail=f"{res.decision}: {res.violations}")
            return self._finish(listing, decision, "failed", "submit_blocked", [f"Submit was blocked by the gateway: {res.violations}"])
        return self._verify(listing, decision, cover_source, req)

    def _verify(self, listing, decision, cover_source, req):
        p = self.profile
        content, _l, _h = self._reread()
        body = page_body(content)
        ref = (re.search(r"Reference:\s*(APP-\d+)", body) or re.search(r"\b(APP-\d+)\b", body))
        if "Application received" not in body or not ref:
            why = "duplicate" if "Duplicate application" in body else "rejected" if "Please fix" in body else "no_confirmation"
            self.store.add_application(self.run_id, listing.job_id, f"not_confirmed_{why}", approved_by=req.decided_by,
                                       cover_source=cover_source, detail=body[:300])
            return self._finish(listing, decision, "failed", f"not_confirmed_{why}",
                                [f"The site did not confirm the application ({why}). It is NOT recorded as submitted."])
        ref = ref.group(1)
        # Independent check: the site's own status page must show this role, this applicant and a status.
        sc, _l2, _h2 = self._page(f"{self.base}/applications/{ref}")
        sb = page_body(sc)
        ok = (f"Application {ref}" in sb and f"Role: {listing.title} at {listing.company}" in sb
              and f"({p.email})" in sb and "Status: Received" in sb)
        self.store.add_application(self.run_id, listing.job_id, "submitted" if ok else "submitted_unverified", ref=ref,
                                   verified=ok, approved_by=req.decided_by, cover_source=cover_source)
        self._event("application_result", job_id=listing.job_id, ref=ref, verified=ok)
        return self._finish(listing, decision, "submitted" if ok else "unverified", "verified" if ok else "status_mismatch",
                            [f"Confirmed by the site as {ref}." if ok else f"Site gave {ref} but its status page did not match."],
                            ref=ref, verified=ok)

    # ------------------------------------------------------------------ report
    def summary(self, status) -> dict:
        by = {}
        for r in self.results:
            by.setdefault(r["outcome"], []).append(r)
        return {"run_id": self.run_id, "status": status, "results": self.results,
                "counts": {k: len(v) for k, v in by.items()}}


OUTCOME_TEXT = {"submitted": "Submitted and verified", "unverified": "Submitted, NOT verified", "not_submitted": "Not submitted",
                "review": "Left for your review", "skip": "Skipped", "failed": "Failed (nothing recorded as sent)", "error": "Error"}


def render_report(summary: dict) -> str:
    lines = [f"# JobPilot run {summary['run_id']}", "", f"Status: **{summary['status']}**", ""]
    c = summary["counts"]
    lines.append("Totals: " + (", ".join(f"{OUTCOME_TEXT.get(k, k)}: {v}" for k, v in sorted(c.items())) or "no listings") + "\n")
    for key in ("submitted", "unverified", "not_submitted", "review", "failed", "skip", "error"):
        rows = [r for r in summary["results"] if r["outcome"] == key]
        if not rows:
            continue
        lines += [f"## {OUTCOME_TEXT[key]}", ""]
        for r in rows:
            ref = f" ({r['ref']})" if r.get("ref") else ""
            lines.append(f"- **{r['job_id']}** {r.get('title') or '?'} at {r.get('company') or '?'}{ref}: " + " ".join(r["reasons"]))
        lines.append("")
    lines.append("Every submission needed a human approval of the exact form values. "
                 "'Verified' means the site's own status page showed the role, applicant and status.")
    return "\n".join(lines) + "\n"
