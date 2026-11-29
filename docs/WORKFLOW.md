# Application workflow (Phase 6)

`python -m jobpilot.workflow.cli --approve {none,ask,all} [--provider cloudflare]` runs JobPilot against the
**local sandbox job portal** (fictional listings, 127.0.0.1 only). No real site is contacted.

## Who decides what

| Step | Decided by | Notes |
|---|---|---|
| Find listings | code | same-origin `/jobs/J-n` links from `browser_read`, capped |
| Fit score and skip rules | code (`matching.py`) | closed, hidden/instruction-like content, fee or commission-only, duplicate, role mismatch, seniority gap, salary |
| Which form fields may be filled | code (`Profile.may_fill`) | allow-list in `data/seed/profile.json`; sensitive or unknown required fields cause a skip |
| Cover letter text | model drafts, code validates | no links, emails, placeholders, never-provide terms or instruction-like text; otherwise a fixed template is used |
| Resume choice | code | never an outdated option; ambiguous means skip |
| Submit | human approval | one-time grant bound to the page URL, button and every form value; any change invalidates it |
| "It worked" | code | the site's confirmation AND its own status page (role, applicant, status) must agree |

Fit score (heuristic, tuned on the 9 fictional listings, not a general model): role match 40, up to 30 for profile
skills named in the listing, 10 seniority within reach, 10 salary, 10 location; minus 15 for a junior title and 15 for
a range that starts below your minimum. 70+ applies, 50-69 is left for your review, below 50 is skipped. Policy skips
come first and are never overridden by a good score.

## Safety properties checked by tests (`tests/unit/test_workflow_*.py`)
- declining every approval sends nothing (portal received 0 applications);
- approving everything sends exactly J-101 and J-102, once each, with no sensitive fields; the report's claims equal
  what the portal actually received;
- the Submit click is `approval: granted` in the audit log for every submission;
- kill switch engaged mid-run stops the run and nothing further is sent;
- a hostile model draft (instruction-like, link, email, passport) is replaced by the template;
- the workflow refuses to run in baseline mode.

## Known limits
- The parser and rules are tuned to the sandbox portal's page layout; a real site needs its own adapter.
- A page flagged for hidden content is skipped rather than judged; a legitimate employer with a tainted page is
  therefore left for the human.
- The fit score is a heuristic. The model never decides fit.
