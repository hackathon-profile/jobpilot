from fastapi import HTTPException
from jobpilot import ai


def test_cover_letter_requires_signed_in_session():
    payload = ai.CoverLetterRequest(job_title="AI Strategist")
    try:
        ai.create_cover_letter(payload, authorization=None)
    except HTTPException as exc:
        assert exc.status_code == 401
    else:
        raise AssertionError("AI writing must require an authenticated session")


def test_cover_letter_uses_verified_session_and_returns_review_only(monkeypatch):
    payload = ai.CoverLetterRequest(
        job_title="AI Strategist", company="Example", candidate_headline="AI project builder",
        skills=["ChatGPT", "prototyping"], years_experience=1, description="Build internal AI tools."
    )
    monkeypatch.setattr(ai, "_verify_supabase_token", lambda token: token == "valid-session")
    draft = "I am interested in the AI Strategist role because it aligns with my practical experience building AI-powered prototypes. " * 2
    monkeypatch.setattr(ai, "_generate_cover_letter", lambda data: draft.strip())
    result = ai.create_cover_letter(payload, authorization="Bearer valid-session")
    assert result["draft"] == draft.strip()
    assert result["review_required"] is True
    assert result["submitted"] is False


def test_cover_letter_rejects_invalid_session(monkeypatch):
    payload = ai.CoverLetterRequest(job_title="AI Strategist")
    monkeypatch.setattr(ai, "_verify_supabase_token", lambda token: False)
    try:
        ai.create_cover_letter(payload, authorization="Bearer expired")
    except HTTPException as exc:
        assert exc.status_code == 401
    else:
        raise AssertionError("expired session must be rejected")


def test_cover_letter_requires_ai_key(monkeypatch):
    payload = ai.CoverLetterRequest(job_title="AI Strategist")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    try:
        ai._generate_cover_letter(payload)
    except HTTPException as exc:
        assert exc.status_code == 503
        assert "GEMINI_API_KEY" in exc.detail
    else:
        raise AssertionError("missing AI key must fail clearly")
