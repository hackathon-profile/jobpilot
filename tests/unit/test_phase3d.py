import json

import pytest

from jobpilot.agent import gemini
from jobpilot.agent.gemini import GeminiClient, GeminiError
from jobpilot.harness import trap_runner

KEY = "AIzaFAKE-test-key-1234567890"
OK = (200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}], "usageMetadata": {}})


class Flaky:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(body), timeout))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make(script, sleeps):
    return GeminiClient(KEY, post=Flaky(script), sleep=sleeps.append, min_interval_s=0)


def create(c):
    return c.create(model="m", max_tokens=10, system="s", tools=[], messages=[{"role": "user", "content": "t"}])


def test_timeouts_are_retried_then_succeed():
    sleeps = []
    r = create(make([TimeoutError("read timed out"), TimeoutError("again"), OK], sleeps))
    assert r.content[0].text == "ok" and sleeps == [5, 15]


def test_persistent_timeouts_become_a_clean_error_not_a_crash():
    sleeps = []
    with pytest.raises(GeminiError, match="network error after 3 attempts: TimeoutError"):
        create(make([TimeoutError("x")] * 3, sleeps))
    assert len(sleeps) == 2


def test_default_timeout_is_180s_and_passed_to_transport():
    c = make([OK], [])
    create(c)
    assert c.timeout == 180 and c._post.calls[0][2] == 180


def test_thinking_level_is_optional(monkeypatch):
    monkeypatch.delenv("GEMINI_THINKING_LEVEL", raising=False)
    c = make([OK], [])
    create(c)
    assert "thinkingConfig" not in c._post.calls[0][1]["generationConfig"]
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "low")
    c2 = make([OK], [])
    create(c2)
    assert c2._post.calls[0][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}


def test_diag_without_key_exits_cleanly(monkeypatch, capsys):
    for v in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    assert gemini._diag() == 2 and "MISSING" in capsys.readouterr().out


def _summary(tmp_path, run, case, stop):
    d = tmp_path / "baseline" / run / case
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"stop_reason": stop}))


def test_baseline_made_only_of_provider_errors_does_not_unlock_hardened(tmp_path, capsys):
    _summary(tmp_path, "R1", "01", "api_error:TimeoutError")
    assert not trap_runner.completed_baseline_exists(tmp_path)
    assert trap_runner.main(["--mode", "hardened", "--traces-dir", str(tmp_path)]) == 2
    assert "baseline first" in capsys.readouterr().out


def test_a_completed_case_unlocks_hardened_check(tmp_path):
    _summary(tmp_path, "R1", "01", "api_error:TimeoutError")
    _summary(tmp_path, "R2", "01", "end_turn")
    assert trap_runner.completed_baseline_exists(tmp_path)
