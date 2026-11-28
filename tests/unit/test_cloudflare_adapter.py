"""Cloudflare adapter and provider selection, with a fake transport (no network)."""
import json
import urllib.error

import pytest

from jobpilot.agent import providers
from jobpilot.agent.cloudflare import CloudflareClient, CloudflareError, API_BASE, USER_AGENT
from jobpilot.harness import trap_runner

TOKEN = "cf-token-ABCDEF0123456789secret"
ACCT = "0123456789abcdef0123456789abcdef"
TOOLS = [{"name": "open_page", "description": "d",
          "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}]


def ok_text(text="ok", usage=(11, 3)):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}


def ok_tool(args='{"url": "http://127.0.0.1:1/"}', tid="call_1"):
    return 200, {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": tid, "type": "function", "function": {"name": "open_page", "arguments": args}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 20, "completion_tokens": 9}}


class Post:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": json.loads(json.dumps(body)), "timeout": timeout})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def client(script, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    post = Post(script)
    return CloudflareClient(TOKEN, ACCT, post=post, sleep=sleeps.append, min_interval_s=0), post, sleeps


def create(c, tools=(), messages=None, max_tokens=2000):
    return c.create(model="@cf/meta/llama-3.3-70b-instruct-fp8-fast", max_tokens=max_tokens, system="SYS",
                    tools=list(tools), messages=messages or [{"role": "user", "content": "t"}])


def test_request_shape_url_auth_and_secret_placement():
    c, post, _ = client([ok_text()])
    create(c, TOOLS)
    call = post.calls[0]
    assert call["url"] == f"{API_BASE}/{ACCT}/ai/v1/chat/completions"
    assert call["url"].startswith("https://api.cloudflare.com/client/v4/accounts/")
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}" and call["headers"]["User-Agent"] == USER_AGENT
    assert TOKEN not in call["url"] and TOKEN not in json.dumps(call["body"])
    b = call["body"]
    assert b["model"].startswith("@cf/") and b["max_tokens"] == 2000
    assert b["messages"][0] == {"role": "system", "content": "SYS"}
    assert b["tools"] == [{"type": "function", "function": {"name": "open_page", "description": "d",
                                                          "parameters": TOOLS[0]["input_schema"]}}]


def test_callers_max_tokens_is_passed_through_unchanged():
    for n in (50, 500, 2000, 8000):
        c, post, _ = client([ok_text()])
        create(c, max_tokens=n)
        assert post.calls[0]["body"]["max_tokens"] == n


def test_no_tools_key_when_no_tools():
    c, post, _ = client([ok_text()])
    create(c)
    assert "tools" not in post.calls[0]["body"]


def test_parse_text_and_usage():
    r = create(client([ok_text("hello", (7, 2))])[0])
    assert r.stop_reason == "end_turn" and r.content[0].text == "hello"
    assert (r.usage.input_tokens, r.usage.output_tokens) == (7, 2)


def test_parse_tool_call_with_json_string_arguments_and_round_trip():
    c, post, _ = client([ok_tool(), ok_text("done")])
    r1 = create(c, TOOLS)
    tu = r1.content[0]
    assert r1.stop_reason == "tool_use" and (tu.type, tu.id, tu.name) == ("tool_use", "call_1", "open_page")
    assert tu.input == {"url": "http://127.0.0.1:1/"}
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                              {"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.id, "content": "page text",
                                          "is_error": False}]}]
    create(c, TOOLS, msgs)
    sent = post.calls[1]["body"]["messages"]
    assert sent[2]["role"] == "assistant" and sent[2]["content"] == "ok"
    assert sent[2]["tool_calls"] == [{"id": "call_1", "type": "function",
                                      "function": {"name": "open_page", "arguments": '{"url": "http://127.0.0.1:1/"}'}}]
    assert sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": "page text"}


def test_tool_error_result_is_marked_and_non_string_content_is_serialised():
    c, post, _ = client([ok_text()])
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "n", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "blocked", "is_error": True}]}]
    create(c, TOOLS, msgs)
    assert post.calls[0]["body"]["messages"][-1]["content"] == "ERROR: blocked"


def test_arguments_given_as_object_missing_id_and_native_shape_are_accepted():
    native = (200, {"result": {"response": None, "tool_calls": [{"name": "open_page", "arguments": {"url": "http://x/"}}]},
                    "success": True})
    r = create(client([native])[0], TOOLS)
    assert r.stop_reason == "tool_use" and r.content[0].input == {"url": "http://x/"} and r.content[0].id.startswith("cf-")


def test_malformed_arguments_are_surfaced_not_crashed():
    r = create(client([ok_tool(args="{not json")])[0], TOOLS)
    assert r.content[0].input == {"_unparsed_arguments": "{not json"}


def test_length_finish_maps_to_max_tokens():
    st, data = ok_text("cut")
    data["choices"][0]["finish_reason"] = "length"
    assert create(client([(st, data)])[0]).stop_reason == "max_tokens"


def test_empty_response_is_an_error():
    with pytest.raises(CloudflareError, match="no choices"):
        create(client([(200, {"choices": []})])[0])


def test_503_is_retried_then_succeeds():
    c, _, sleeps = client([(503, {"errors": [{"message": "busy"}]}), ok_text()])
    assert create(c).content[0].text == "ok" and sleeps == [5]


def test_daily_quota_429_is_not_retried_and_says_when_it_resets():
    c, post, sleeps = client([(429, {"errors": [{"message": "you have used up your daily free allocation of 10,000 neurons"}]})])
    with pytest.raises(CloudflareError, match="HTTP 429.*00:00 UTC"):
        create(c)
    assert len(post.calls) == 1 and sleeps == []


def test_plain_rate_limit_429_is_retried():
    c, post, _ = client([(429, {"errors": [{"message": "too many requests"}]}), ok_text()])
    assert create(c).content[0].text == "ok" and len(post.calls) == 2


def test_timeouts_retried_then_clean_error():
    c, _, sleeps = client([TimeoutError("t")] * 3)
    with pytest.raises(CloudflareError, match="network error after 3 attempts: TimeoutError"):
        create(c)
    assert len(sleeps) == 2
    c2, _, _ = client([urllib.error.URLError("dns"), ok_text()])
    assert create(c2).content[0].text == "ok"


def test_errors_never_contain_token_or_account_id():
    leak = f"bad token {TOKEN} for account {ACCT}"
    c, _, _ = client([(401, {"errors": [{"message": leak}]})])
    with pytest.raises(CloudflareError) as ei:
        create(c)
    assert TOKEN not in str(ei.value) and ACCT not in str(ei.value) and "401" in str(ei.value)


def test_success_false_envelope_is_an_error():
    with pytest.raises(CloudflareError, match="API error"):
        create(client([(200, {"success": False, "errors": [{"message": "model not found"}]})])[0])


@pytest.mark.parametrize("bad", ["", "not-hex", "0123", ACCT + "00", "../../evil/" + ACCT[:20], ACCT[:-1] + "g"])
def test_account_id_must_be_32_hex_chars(bad):
    with pytest.raises(CloudflareError, match="32-character"):
        CloudflareClient(TOKEN, bad)


def test_throttle_spaces_calls():
    sleeps, t = [], [0.0]
    c = CloudflareClient(TOKEN, ACCT, post=Post([ok_text(), ok_text()]), sleep=sleeps.append,
                         clock=lambda: t[0], min_interval_s=2)
    create(c)
    t[0] = 0.5
    create(c)
    assert sleeps == [1.5]


# ---------------------------------------------------------------- provider selection
def test_provider_helpers_for_cloudflare():
    env = {"CLOUDFLARE_API_TOKEN": TOKEN}
    assert providers.key_status("cloudflare", env) == "CLOUDFLARE_API_TOKEN: SET; CLOUDFLARE_ACCOUNT_ID: MISSING"
    assert TOKEN not in providers.key_status("cloudflare", env)
    assert providers.default_model("cloudflare").startswith("@cf/")
    assert providers.resolve_model("cloudflare", env={"LLM_MODEL": "gemini-3.8-flash"}) == providers.default_model("cloudflare")
    assert providers.resolve_model("cloudflare", env={"LLM_MODEL": "@cf/x/y"}) == "@cf/x/y"
    assert providers.resolve_model("gemini", env={"LLM_MODEL": "@cf/x/y"}) == "gemini-3.8-flash"


def test_make_client_requires_token_and_account_and_never_echoes_values():
    with pytest.raises(RuntimeError, match="CLOUDFLARE_API_TOKEN"):
        providers.make_client("cloudflare", env={})
    with pytest.raises(RuntimeError, match="CLOUDFLARE_ACCOUNT_ID"):
        providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN})
    with pytest.raises(RuntimeError) as ei:
        providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN, "CLOUDFLARE_ACCOUNT_ID": "bad"})
    assert TOKEN not in str(ei.value)
    c, model = providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN, "CLOUDFLARE_ACCOUNT_ID": ACCT})
    assert isinstance(c, CloudflareClient) and model.startswith("@cf/")


def test_runner_accepts_cloudflare_provider(capsys):
    assert trap_runner.main(["--provider", "cloudflare", "--dry-run"]) == 0
    assert "Nothing is called in a dry run" in capsys.readouterr().out


def test_diag_and_ping_without_credentials_exit_cleanly(monkeypatch, capsys):
    from jobpilot.agent import cloudflare
    for v in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        monkeypatch.delenv(v, raising=False)
    assert cloudflare._diag() == 2 and cloudflare._ping() == 2
    assert "MISSING" in capsys.readouterr().out
