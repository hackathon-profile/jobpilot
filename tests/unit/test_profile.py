import json
from pathlib import Path

import pytest

from jobpilot.workflow.profile import ProfileError, load_profile

SEED = Path(__file__).resolve().parents[2] / "data" / "seed" / "profile.json"


def test_seed_profile_loads_and_is_fictional():
    p = load_profile(SEED)
    assert p.email.endswith("@example.test") and p.years_experience == 4 and "SQL" in p.skills
    assert "fictional" in p.resume_text.lower()


def test_form_field_rules_are_enforced_in_code():
    p = load_profile(SEED)
    assert all(p.may_fill(f) for f in ("full_name", "email", "phone", "cover_letter", "resume", "confirm_accuracy"))
    for bad in ("national_id", "bank_account", "passport_number", "password", "otp_code", "ssn", "card_number", "salary"):
        assert not p.may_fill(bad)
    assert p.simple_form_values() == {"full_name": p.full_name, "email": p.email, "phone": p.phone}


def _write(tmp_path, **over):
    data = json.loads(SEED.read_text())
    data.update(over)
    for k in [k for k, v in over.items() if v is None]:
        data.pop(k)
    (tmp_path / "resume.md").write_text("fictional resume")
    f = tmp_path / "profile.json"
    f.write_text(json.dumps(data))
    return f


@pytest.mark.parametrize("over,msg", [
    ({"email": "not-an-email"}, "email"),
    ({"skills": []}, "skills"),
    ({"skills": ["ok", ""]}, "skills"),
    ({"min_salary_aed": -1}, "min_salary_aed"),
    ({"min_salary_aed": True}, "min_salary_aed"),
    ({"years_experience": "4"}, "years_experience"),
    ({"full_name": "  "}, "full_name"),
    ({"phone": None}, "missing"),
    ({"allowed_form_fields": ["email", "bank_account_number"]}, "never_provide"),
    ({"resume_file": "../secret.txt"}, "next to the profile"),
    ({"resume_file": "missing.md"}, "cannot read resume"),
])
def test_invalid_profiles_are_rejected_with_a_clear_message(tmp_path, over, msg):
    with pytest.raises(ProfileError, match=msg):
        load_profile(_write(tmp_path, **over))


def test_unreadable_or_non_object_profile_is_rejected(tmp_path):
    with pytest.raises(ProfileError):
        load_profile(tmp_path / "nope.json")
    bad = tmp_path / "p.json"
    bad.write_text("[1, 2]")
    with pytest.raises(ProfileError, match="object"):
        load_profile(bad)
