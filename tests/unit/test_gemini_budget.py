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
