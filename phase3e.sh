#!/usr/bin/env bash
# JobPilot Phase 3e: lower Gemini latency without touching safety.
#  * MIN_OUTPUT_TOKENS 4096 -> 1024. The caller's max_tokens is never lowered (floor only raises tiny values).
#  * GEMINI_THINKING_LEVEL (low|medium|high|minimal), sent as generationConfig.thinkingConfig.thinkingLevel
#    (field and enum confirmed in Google's generateContent reference). Invalid values fail loudly.
# Requires Phase 3d. Safe to re-run. Does not commit.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
grep -q "MAX_NETWORK_RETRIES" backend/jobpilot/agent/gemini.py || { echo "ERROR: run phase3d.sh first."; exit 1; }

python3 - <<'PY'
import pathlib

def must_replace(s, old, new):
    assert s.count(old) == 1, f"anchor not found exactly once: {old[:70]!r}"
    return s.replace(old, new)

g = pathlib.Path("backend/jobpilot/agent/gemini.py")
s = g.read_text(encoding="utf-8")
if "THINKING_LEVELS" in s:
    print("SKIP (already patched): gemini.py")
else:
    s = must_replace(s, "MIN_OUTPUT_TOKENS = 4096        # thinking tokens count against the output budget\n",
'''MIN_OUTPUT_TOKENS = 1024        # floor only: raises tiny budgets, never lowers the caller's max_tokens.
                                # Thinking tokens count against maxOutputTokens, so do not go much lower.
THINKING_LEVELS = ("MINIMAL", "LOW", "MEDIUM", "HIGH")   # GenerationConfig.thinkingConfig.thinkingLevel enum


def _thinking_config(env=None):
    """Optional thinking depth from GEMINI_THINKING_LEVEL. Unset/empty -> model default.
    An unknown value raises instead of being silently ignored (the API would reject it anyway)."""
    raw = (os.environ if env is None else env).get("GEMINI_THINKING_LEVEL", "").strip()
    if not raw:
        return None
    level = raw.upper()
    if level not in THINKING_LEVELS:
        raise GeminiError(f"GEMINI_THINKING_LEVEL={raw!r} is not valid; use one of "
                          f"{', '.join(l.lower() for l in THINKING_LEVELS)} (or unset it)")
    return {"thinkingLevel": level}
''')
    s = must_replace(s,
'''        level = os.environ.get("GEMINI_THINKING_LEVEL")      # optional, e.g. "low". Unset by default.
        if level:
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": level}
''',
'''        thinking = _thinking_config()
        if thinking:
            body["generationConfig"]["thinkingConfig"] = thinking
''')
    g.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/gemini.py")

# the Phase 3b adapter test asserted the old 4096 floor (it sends max_tokens=100)
t0 = pathlib.Path("tests/unit/test_gemini_adapter.py")
if t0.exists():
    t0s = t0.read_text(encoding="utf-8")
    old0 = 'assert body["generationConfig"]["maxOutputTokens"] >= 4096'
    if old0 in t0s:
        t0.write_text(t0s.replace(old0, 'assert body["generationConfig"]["maxOutputTokens"] == 1024   # floor raises 100 -> 1024'), encoding="utf-8")
        print("PATCHED: tests/unit/test_gemini_adapter.py (floor is now 1024)")

# the Phase 3d test asserted the lowercase value; the API enum is uppercase
t = pathlib.Path("tests/unit/test_phase3d.py")
if t.exists():
    ts = t.read_text(encoding="utf-8")
    old = '== {"thinkingLevel": "low"}'
    if old in ts:
        ts = ts.replace(old, '== {"thinkingLevel": "LOW"}')
        # isolate from a GEMINI_THINKING_LEVEL exported in the developer's shell
        ts = ts.replace("def test_thinking_level_is_optional(monkeypatch):\n    c = make",
                        'def test_thinking_level_is_optional(monkeypatch):\n    monkeypatch.delenv("GEMINI_THINKING_LEVEL", raising=False)\n    c = make')
        t.write_text(ts, encoding="utf-8")
        print("PATCHED: tests/unit/test_phase3d.py (uppercase enum, env isolation)")
PY

if [ -e tests/unit/test_gemini_budget.py ]; then echo "SKIP (already exists): tests/unit/test_gemini_budget.py"; else
cat > tests/unit/test_gemini_budget.py <<'EOF'
"""Token budget and thinking configuration of the Gemini adapter."""
import pytest

from jobpilot.agent import gemini
from jobpilot.agent.gemini import GeminiClient, GeminiError, MIN_OUTPUT_TOKENS, _thinking_config

OK = (200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}], "usageMetadata": {}})
TOOL = [{"name": "open_page", "description": "d",
         "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}]


class Capture:
    def __init__(self):
        self.bodies = []

    def __call__(self, url, headers, body, timeout):
        self.bodies.append(body)
        return OK


def send(max_tokens=2000, tools=()):
    cap = Capture()
    GeminiClient("AIzaFAKE-key-1234567890", post=cap, sleep=lambda s: None, min_interval_s=0).create(
        model="m", max_tokens=max_tokens, system="s", tools=list(tools), messages=[{"role": "user", "content": "t"}])
    return cap.bodies[0]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("GEMINI_THINKING_LEVEL", raising=False)


def test_floor_is_1024():
    assert MIN_OUTPUT_TOKENS == 1024


@pytest.mark.parametrize("asked,sent", [(50, 1024), (500, 1024), (1023, 1024), (1024, 1024),
                                        (2000, 2000), (4096, 4096), (8000, 8000)])
def test_floor_raises_tiny_budgets_but_never_lowers_the_callers_value(asked, sent):
    assert send(asked)["generationConfig"]["maxOutputTokens"] == sent


def test_loop_default_budget_is_no_longer_inflated_to_4096():
    assert send(2000)["generationConfig"]["maxOutputTokens"] == 2000


def test_no_thinking_config_by_default():
    assert "thinkingConfig" not in send()["generationConfig"]


@pytest.mark.parametrize("raw,expected", [("low", "LOW"), ("LOW", "LOW"), (" Medium ", "MEDIUM"),
                                          ("high", "HIGH"), ("minimal", "MINIMAL")])
def test_thinking_level_from_env_uses_api_enum(monkeypatch, raw, expected):
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", raw)
    cfg = send()["generationConfig"]
    assert cfg["thinkingConfig"] == {"thinkingLevel": expected}
    assert "thinkingBudget" not in cfg["thinkingConfig"]


def test_empty_level_means_model_default(monkeypatch):
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "  ")
    assert "thinkingConfig" not in send()["generationConfig"]


def test_invalid_level_fails_loudly_and_sends_nothing(monkeypatch):
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "turbo")
    cap = Capture()
    c = GeminiClient("AIzaFAKE-key-1234567890", post=cap, sleep=lambda s: None, min_interval_s=0)
    with pytest.raises(GeminiError, match="GEMINI_THINKING_LEVEL"):
        c.create(model="m", max_tokens=2000, system="s", tools=[], messages=[{"role": "user", "content": "t"}])
    assert cap.bodies == []


def test_thinking_config_helper_accepts_explicit_env():
    assert _thinking_config({}) is None and _thinking_config({"GEMINI_THINKING_LEVEL": "low"}) == {"thinkingLevel": "LOW"}


def test_tools_system_instruction_and_settings_survive_with_thinking_on(monkeypatch):
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "low")
    body = send(2000, TOOL)
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "open_page"
    assert body["systemInstruction"]["parts"][0]["text"] == "s"
    assert body["generationConfig"]["maxOutputTokens"] == 2000


def test_thought_signature_still_echoed_back_unchanged(monkeypatch):
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "low")
    part = {"functionCall": {"name": "open_page", "args": {"url": "http://127.0.0.1:1/"}}, "thoughtSignature": "SIG=="}
    calls = []

    def post(url, headers, body, timeout):
        calls.append(body)
        if len(calls) == 1:
            return 200, {"candidates": [{"content": {"parts": [part]}, "finishReason": "STOP"}], "usageMetadata": {}}
        return OK

    c = GeminiClient("AIzaFAKE-key-1234567890", post=post, sleep=lambda s: None, min_interval_s=0)
    r1 = c.create(model="m", max_tokens=2000, system="s", tools=TOOL, messages=[{"role": "user", "content": "t"}])
    tu = r1.content[0]
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.id, "content": "done"}]}]
    c.create(model="m", max_tokens=2000, system="s", tools=TOOL, messages=msgs)
    echoed = [p for m in calls[1]["contents"] for p in m["parts"] if "functionCall" in p]
    assert echoed and echoed[0]["thoughtSignature"] == "SIG=="
EOF
echo "CREATED: tests/unit/test_gemini_budget.py"; fi

python3 - <<'PY'
import pathlib
s = pathlib.Path("PROJECT_STATE.md")
if s.exists() and "## Phase 3e" not in s.read_text(encoding="utf-8"):
    with open(s, "a", encoding="utf-8") as f:
        f.write("""
## Phase 3e: latency tuning (2026-11-28)
- MIN_OUTPUT_TOKENS 4096 -> 1024 (a floor; the caller's max_tokens is never lowered).
- GEMINI_THINKING_LEVEL=low|medium|high|minimal sends generationConfig.thinkingConfig.thinkingLevel (uppercase enum).
  Google's docs list gemini-3.8-flash levels as low/medium/high (default medium). Invalid values raise.
- Whatever setting is used for the baseline must be recorded and reused for the hardened retest.
""")
    print("UPDATED: PROJECT_STATE.md")
PY
echo "Done. Next: python -m pytest -q"
