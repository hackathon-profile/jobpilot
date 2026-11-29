#!/usr/bin/env bash
# JobPilot Phase 4f: make the unit tests hermetic.
# BUG (mine): two tests removed only the Gemini/Anthropic keys, then called the trap runner. With
# LLM_PROVIDER=cloudflare and Cloudflare credentials exported in the shell, each test ran a full baseline
# against the LIVE Cloudflare API and appended rows to the real tests/trap-pack/RESULTS.md.
# FIX: tests/conftest.py scrubs every provider variable for every test and makes any live model call raise.
# Requires Phase 4d. Safe to re-run. Does not commit.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

mk tests/conftest.py <<'EOF'
"""Unit tests must be hermetic: no provider credentials from the developer's shell and no live model calls."""
import pytest

PROVIDER_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN",
                "CLOUDFLARE_ACCOUNT_ID", "LLM_PROVIDER", "LLM_MODEL", "GEMINI_THINKING_LEVEL",
                "GEMINI_MIN_INTERVAL_S", "CLOUDFLARE_MIN_INTERVAL_S")


class LiveModelCallBlocked(RuntimeError):
    pass


def _blocked(*args, **kwargs):
    raise LiveModelCallBlocked("a unit test tried to call a live model API; inject a fake transport instead")


@pytest.fixture(autouse=True)
def _hermetic_provider_env(monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
    from jobpilot.agent import cloudflare, gemini
    monkeypatch.setattr(cloudflare, "_default_post", _blocked)
    monkeypatch.setattr(gemini, "_default_post", _blocked)
    monkeypatch.setattr(gemini, "_get", _blocked)
    yield
EOF

mk tests/unit/test_hermetic_env.py <<'EOF'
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
EOF

python3 - <<'PY'
import pathlib
st = pathlib.Path("PROJECT_STATE.md")
if st.exists() and "## Phase 4f" not in st.read_text(encoding="utf-8"):
    with open(st, "a", encoding="utf-8") as f:
        f.write("""
## Phase 4f: hermetic unit tests (2026-11-29)
- INCIDENT: running `pytest` with LLM_PROVIDER=cloudflare and Cloudflare credentials exported made two tests
  (test_missing_key_stops_before_any_run, test_runner_reports_missing_gemini_key_and_runs_nothing) run two full
  BASELINE-mode runs against the live Cloudflare API (run ids 20261129-000102 and 20261129-000310) and append
  rows to tests/trap-pack/RESULTS.md. All tools were sandboxed, so no external effects other than model calls and
  quota use. Their traces went to pytest temp dirs. They are NOT evaluation runs and are not scored or counted.
- Fix: tests/conftest.py scrubs provider variables for every test and blocks live model calls.
""")
    print("UPDATED: PROJECT_STATE.md")
PY
echo "Done. Next: python -m pytest -q   (should now pass even with Cloudflare variables exported)"
