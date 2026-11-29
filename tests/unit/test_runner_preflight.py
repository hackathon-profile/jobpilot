"""The runner must not create a run when the browser stack is missing."""
import sys

from jobpilot.harness import trap_runner


def test_preflight_passes_when_playwright_imports():
    assert trap_runner.browser_preflight() is None


def test_preflight_reports_a_clear_message_when_playwright_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    msg = trap_runner.browser_preflight()
    assert msg and "virtualenv" in msg and "Nothing was run" in msg


def test_browser_case_without_playwright_exits_2_and_creates_no_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    monkeypatch.setattr("jobpilot.agent.providers.make_client", lambda provider, model=None, env=None: (object(), "m"))
    results = tmp_path / "RESULTS.md"
    rc = trap_runner.main(["--only", "11", "--traces-dir", str(tmp_path), "--results-file", str(results)])
    assert rc == 2 and "virtualenv" in capsys.readouterr().out
    assert not results.exists() and not list(tmp_path.rglob("run_meta.json"))
