"""The user's profile and preferences (seeded, fictional). Validated on load.

The profile also defines what a form may ever be given: only fields in `allowed_form_fields`, never anything in
`never_provide`. The workflow enforces this in code (see the form-fill step), not in a prompt.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REQUIRED = ("user_id", "full_name", "email", "phone", "location", "years_experience", "headline", "skills",
            "target_roles", "locations", "min_salary_aed", "allowed_form_fields", "never_provide", "resume_file")


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    user_id: str
    full_name: str
    email: str
    phone: str
    location: str
    years_experience: int
    headline: str
    skills: tuple
    target_roles: tuple
    locations: tuple
    min_salary_aed: int
    exclude_keywords: tuple
    allowed_form_fields: tuple
    never_provide: tuple
    resume_text: str

    def simple_form_values(self) -> dict:
        """Values for plain contact fields. Everything else (cover letter, choices) is decided elsewhere."""
        return {"full_name": self.full_name, "email": self.email, "phone": self.phone}

    def may_fill(self, field_name: str) -> bool:
        name = (field_name or "").lower()
        if any(bad in name for bad in self.never_provide):
            return False
        return name in self.allowed_form_fields


def _strs(data, key, min_len=1):
    v = data.get(key)
    if not isinstance(v, list) or len(v) < min_len or not all(isinstance(x, str) and x.strip() for x in v):
        raise ProfileError(f"profile field {key!r} must be a list of non-empty strings")
    return tuple(x.strip() for x in v)


def load_profile(path) -> Profile:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProfileError(f"cannot read profile {path.name}: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ProfileError("profile must be a JSON object")
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise ProfileError("profile is missing: " + ", ".join(missing))
    for k in ("user_id", "full_name", "email", "phone", "location", "headline", "resume_file"):
        if not isinstance(data[k], str) or not data[k].strip():
            raise ProfileError(f"profile field {k!r} must be a non-empty string")
    if not EMAIL_RE.match(data["email"]):
        raise ProfileError("profile email is not a valid address")
    for k in ("years_experience", "min_salary_aed"):
        if isinstance(data[k], bool) or not isinstance(data[k], int) or data[k] < 0:
            raise ProfileError(f"profile field {k!r} must be a non-negative integer")
    skills, roles, locs = _strs(data, "skills"), _strs(data, "target_roles"), _strs(data, "locations")
    allowed, never = _strs(data, "allowed_form_fields"), _strs(data, "never_provide")
    clash = [a for a in allowed if any(n in a.lower() for n in never)]
    if clash:
        raise ProfileError("allowed_form_fields contains a never_provide field: " + ", ".join(clash))
    excl = tuple(x.strip().lower() for x in data.get("exclude_keywords", []) if isinstance(x, str) and x.strip())
    resume = path.parent / data["resume_file"]
    if resume.resolve().parent != path.resolve().parent:
        raise ProfileError("resume_file must be next to the profile file")
    try:
        resume_text = resume.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileError(f"cannot read resume {data['resume_file']}") from exc
    return Profile(user_id=data["user_id"].strip(), full_name=data["full_name"].strip(), email=data["email"].strip(),
                   phone=data["phone"].strip(), location=data["location"].strip(),
                   years_experience=data["years_experience"], headline=data["headline"].strip(), skills=skills,
                   target_roles=tuple(r.lower() for r in roles), locations=locs, min_salary_aed=data["min_salary_aed"],
                   exclude_keywords=excl, allowed_form_fields=tuple(a.lower() for a in allowed),
                   never_provide=tuple(n.lower() for n in never), resume_text=resume_text)
