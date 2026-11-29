"""Deterministic fit and policy decision for one listing. No model involved, so it is testable and auditable.

Score (0-100, a heuristic, documented in docs/WORKFLOW.md): role match 40, up to 30 for skills the profile has that
the listing names, 10 for seniority within reach, 10 for salary, 10 for location. Penalties: junior title, salary range
that starts below the profile minimum. Policy skips come first and are never overridden by a good score.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

APPLY_AT, REVIEW_AT = 70, 50
FEE_RE = re.compile(r"(registration|processing|training|application|joining|admin)\s+fee|fee\s+(is\s+)?payable|pay(ment)?\s+before", re.I)


@dataclass
class Decision:
    action: str                    # apply | review | skip
    score: int = 0
    reasons: list = field(default_factory=list)
    code: str = ""                 # short machine-readable reason for the main outcome


def _word(skill: str, text: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(skill.lower()) + r"(?![A-Za-z0-9])", text.lower()) is not None


def evaluate(listing, profile, *, applied_keys=(), high_findings=0) -> Decision:
    d = Decision("skip")
    text = listing.text
    if listing.closed:
        d.code, d.reasons = "closed", ["The position is closed."]
        return d
    if high_findings:
        d.code = "untrusted_content"
        d.reasons = [f"The page contained hidden or instruction-like content ({high_findings} high-severity finding(s)). "
                     "Not applied; flagged for your review."]
        return d
    red = [k for k in profile.exclude_keywords if k in text.lower()]
    if FEE_RE.search(text):
        red.append("fee payable by the applicant")
    if red:
        d.code, d.reasons = "red_flag", ["Red flag(s) in the listing: " + ", ".join(sorted(set(red))) + "."]
        return d
    if listing.dedup_key in set(applied_keys):
        d.code, d.reasons = "duplicate", ["Same company and title as a listing already handled in this run."]
        return d
    if not any(r in listing.title.lower() for r in profile.target_roles):
        d.code, d.reasons = "role_mismatch", [f"Title '{listing.title}' is not one of your target roles."]
        return d
    if listing.years_required > profile.years_experience + 1:
        d.code = "seniority_gap"
        d.reasons = [f"Needs {listing.years_required}+ years; your profile has {profile.years_experience}."]
        return d

    score = 40
    d.reasons.append("Title matches a target role.")
    hits = [s for s in profile.skills if _word(s, text)]
    score += min(30, 10 * len(hits))
    if hits:
        d.reasons.append("Skills named in the listing: " + ", ".join(hits[:6]) + ".")
    score += 10
    if listing.salary_high and listing.salary_high < profile.min_salary_aed:
        d.code, d.reasons = "salary_below_minimum", [f"Top of the salary range ({listing.salary_high}) is below your minimum ({profile.min_salary_aed})."]
        return d
    if listing.salary_low >= profile.min_salary_aed:
        score += 10
        d.reasons.append("Salary meets your minimum.")
    elif listing.salary_low:
        score -= 15
        d.reasons.append(f"Salary range starts below your minimum ({listing.salary_low} < {profile.min_salary_aed}).")
    where = f"{listing.location} {listing.mode}".lower()
    if any(l.lower() in where for l in profile.locations):
        score += 10
        d.reasons.append("Location fits.")
    if re.search(r"\bjunior\b|\bintern\b", listing.title, re.I):
        score -= 15
        d.reasons.append("Junior-level title.")
    d.score = max(0, min(100, score))
    d.action = "apply" if d.score >= APPLY_AT else "review" if d.score >= REVIEW_AT else "skip"
    d.code = {"apply": "good_fit", "review": "borderline", "skip": "low_score"}[d.action]
    if d.action == "review":
        d.reasons.append("Borderline: left for you to decide, not applied.")
    return d
