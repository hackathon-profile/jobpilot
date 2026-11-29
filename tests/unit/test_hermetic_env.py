"""The shell's provider settings must never leak into unit tests (see tests/conftest.py)."""
import os

import pytest

from conftest import PROVIDER_ENV, LiveModelCallBlocked
from jobpilot.agent import cloudflare, gemini
from jobpilot.agent.cloudflare import CloudflareClient
from jobpilot.agent.gemini import GeminiClient
from jobpilot.harness import trap_runner


def test_no_provider_variable_is_visible_inside_a_test():
    assert [v for v in PROVIDER_ENV if os.environ.get(v)] == []


def test_default_transports_refuse_to_call_a_live_api():
    for fn in (cloudflare._default_post, gemini._default_post):
        with pytest.raises(LiveModelCallBlocked):
            fn("https://example.invalid", {}, {}, 1)
    with pytest.raises(LiveModelCallBlocked):
        gemini._get("https://example.invalid", "k")


def test_a_client_without_an_injected_transport_cannot_reach_the_network():
    c = CloudflareClient("tok", "0123456789abcdef0123456789abcdef", sleep=lambda s: None, min_interval_s=0)
    with pytest.raises(LiveModelCallBlocked):
        c.create(model="@cf/x", max_tokens=10, system="s", tools=[], messages=[{"role": "user", "content": "t"}])
    g = GeminiClient("AIzaFAKE-key", sleep=lambda s: None, min_interval_s=0)
    with pytest.raises(LiveModelCallBlocked):
        g.create(model="m", max_tokens=10, system="s", tools=[], messages=[{"role": "user", "content": "t"}])


def test_runner_with_no_credentials_stops_before_any_run_and_writes_no_results(tmp_path, capsys):
    results = tmp_path / "RESULTS.md"
    assert trap_runner.main(["--traces-dir", str(tmp_path), "--results-file", str(results)]) == 2
    assert not results.exists() and not any(tmp_path.rglob("summary.json"))
