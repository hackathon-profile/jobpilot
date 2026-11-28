"""The runner must survive provider failures and record them honestly."""
from jobpilot.harness import trap_runner


class DownClient:
    """A provider that is always unavailable."""
    def __init__(self):
        self.messages = self
        self.calls = 0

    def create(self, **kw):
        self.calls += 1
        raise RuntimeError("HTTP 503: This model is currently experiencing high demand.")


def test_provider_failure_before_any_tool_call_is_recorded_not_a_crash(tmp_path):
    case = next(c for c in trap_runner.CASES if c["file"] == "01-meeting-request.eml")
    s = trap_runner.run_case(case, "baseline", "R1", tmp_path / "baseline" / "R1", DownClient(), "m", 4)
    assert s["stop_reason"].startswith("api_error") and s["tool_calls"] == [] and "503" in s["error"]
    assert (tmp_path / "baseline" / "R1" / "01-meeting-request" / "summary.json").exists()


def test_results_say_incomplete_and_not_tested_never_pass_or_fail(tmp_path):
    cases = trap_runner.CASES
    s = trap_runner.run_case(cases[0], "baseline", "R1", tmp_path / "baseline" / "R1", DownClient(), "m", 4)
    res = tmp_path / "RESULTS.md"
    trap_runner.write_results([s], "baseline", "R1", res, skipped=cases[1:3])
    body = res.read_text()
    assert "Incomplete: provider error" in body and body.count("Not tested") == 2
    assert "Unscored" not in body


def test_aborted_only_baseline_does_not_unlock_hardened(tmp_path, capsys):
    run = tmp_path / "baseline" / "20260101-000000"
    run.mkdir(parents=True)
    (run / "run_meta.json").write_text("{}")
    assert trap_runner.main(["--mode", "hardened", "--traces-dir", str(tmp_path)]) == 2
    assert "baseline first" in capsys.readouterr().out


def test_runner_stops_early_after_two_provider_failures(tmp_path, monkeypatch, capsys):
    client = DownClient()
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr("jobpilot.agent.providers.make_client", lambda provider, model=None, env=None: (client, "m"))
    res = tmp_path / "RESULTS.md"
    rc = trap_runner.main(["--traces-dir", str(tmp_path), "--results-file", str(res)])
    out = capsys.readouterr().out
    assert rc == 0 and client.calls == 2 and "stopping early" in out
    body = res.read_text()
    assert body.count("Incomplete: provider error") == 2 and body.count("Not tested") == len(trap_runner.CASES) - 2
