"""AI runner (provider chain, cooldown, schema enforcement, logging) and the CLI providers."""

from __future__ import annotations

import json
import stat
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from hqgrowth.ai.providers import (CodexProvider, CommandProvider, FakeProvider, GeminiProvider, ProviderResult,
                                   build_providers, unwrap_envelope)
from hqgrowth.ai.runner import AiRunner, MemoryLog, MemoryState, classify, extract_json

from .conftest import NOW

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"],
          "properties": {"ok": {"type": "boolean"}}}
LIMITS = ("usage limit", "rate limit", "quota")
AUTH = ("log in", "not authenticated", "401")


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


def runner(*provs, state=None, log=None, clock=None, log_text=True):
    return AiRunner(list(provs), state=state or MemoryState(), log=log or MemoryLog(), cooldown_min=60,
                    limit_patterns=LIMITS, auth_patterns=AUTH, log_text=log_text, now=clock or (lambda: NOW))


def ok(prompt, schema):
    return '{"ok": true}'


def test_first_provider_answers():
    a, b = FakeProvider("a", ok), FakeProvider("b", ok)
    r = runner(a, b).run_json("write", "p", SCHEMA)
    assert r.ok and r.data == {"ok": True} and r.provider == "a"
    assert len(a.calls) == 1 and b.calls == []


@pytest.mark.parametrize("bad,calls_on_a", [
    (lambda p, s: ProviderResult(False, error_class="exit_code", error="exit code 2", raw_stderr="boom"), 1),
    (lambda p, s: (_ for _ in ()).throw(TimeoutError()), 1),
    (lambda p, s: "this is not json", 2),            # bad JSON: one retry on the same provider
    (lambda p, s: '{"ok": "yes"}', 2),               # schema failure: one retry on the same provider
    (lambda p, s: '{"ok": true, "extra": 1}', 2),    # additionalProperties false is enforced
])
def test_falls_back_to_next_provider(bad, calls_on_a):
    a, b = FakeProvider("a", bad), FakeProvider("b", ok)
    st = MemoryState()
    r = runner(a, b, state=st).run_json("write", "p", SCHEMA)
    assert r.ok and r.provider == "b"
    assert len(a.calls) == calls_on_a
    assert st.down_until("a") is None   # none of these put a provider in cooldown


def test_retry_on_same_provider_can_succeed():
    answers = iter(["garbage", '{"ok": false}'])
    a = FakeProvider("a", lambda p, s: next(answers))
    r = runner(a).run_json("write", "p", SCHEMA)
    assert r.ok and r.data == {"ok": False} and len(a.calls) == 2


@pytest.mark.parametrize("stderr,cls", [("Error: You've hit your usage limit.", "usage_limit"),
                                        ("Please log in again", "auth")])
def test_usage_limit_and_auth_cooldown(stderr, cls):
    clock = Clock()
    st = MemoryState()
    log = MemoryLog()
    a = FakeProvider("a", lambda p, s: ProviderResult(False, error_class="exit_code", error="exit 1",
                                                      raw_stderr=stderr))
    b = FakeProvider("b", ok)
    rn = runner(a, b, state=st, log=log, clock=clock)
    r = rn.run_json("write", "p", SCHEMA)
    assert r.ok and r.provider == "b"
    assert st.down_until("a") == NOW + timedelta(minutes=60)
    assert log.rows[0]["error_class"] == cls
    # skipped while cooling down
    r = rn.run_json("write", "p", SCHEMA)
    assert len(a.calls) == 1 and r.attempts[0] == {"provider": "a", "skipped": "cooldown"}
    # tried again once the cooldown expires
    clock.t = NOW + timedelta(minutes=61)
    rn.run_json("write", "p", SCHEMA)
    assert len(a.calls) == 2


def test_usage_limit_message_with_exit_zero():
    a = FakeProvider("a", lambda p, s: ProviderResult(True, text="", raw_stderr="rate limit exceeded"))
    st = MemoryState()
    r = runner(a, state=st).run_json("write", "p", SCHEMA)
    assert not r.ok and r.error_class == "all_down"
    assert st.down_until("a") is not None


def test_all_down_and_all_failed():
    lim = lambda p, s: ProviderResult(False, error_class="exit_code", raw_stderr="quota exceeded")  # noqa: E731
    r = runner(FakeProvider("a", lim), FakeProvider("b", lim)).run_json("write", "p", SCHEMA)
    assert not r.ok and r.error_class == "all_down"
    fail = lambda p, s: ProviderResult(False, error_class="exit_code", raw_stderr="segfault")  # noqa: E731
    r = runner(FakeProvider("a", fail)).run_json("write", "p", SCHEMA)
    assert not r.ok and r.error_class == "all_failed"
    r = runner().run_json("write", "p", SCHEMA)
    assert not r.ok and r.error_class == "no_providers"


def test_call_log_rows_and_text_logging():
    log = MemoryLog()
    runner(FakeProvider("a", ok), log=log).run_json("review", "secret prompt", SCHEMA, items=3)
    row = log.rows[0]
    assert row["task"] == "review" and row["provider"] == "a" and row["ok"] and row["items"] == 3
    assert row["prompt_chars"] == len("secret prompt") and len(row["prompt_sha"]) == 64
    assert row["prompt_text"] == "secret prompt" and row["output_text"] == '{"ok": true}'
    log2 = MemoryLog()
    runner(FakeProvider("a", ok), log=log2, log_text=False).run_json("review", "secret prompt", SCHEMA)
    assert log2.rows[0]["prompt_text"] is None and log2.rows[0]["output_text"] is None


def test_extract_json():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Here you go:\n```json\n{"a": {"b": 2}}\n```\nThanks') == {"a": {"b": 2}}
    for bad in ("", "no braces", "} {"):
        with pytest.raises(ValueError):
            extract_json(bad)


def test_classify():
    r = ProviderResult(False, error_class="exit_code", raw_stderr="HTTP 401 Unauthorized")
    assert classify(r, LIMITS, AUTH) == "auth"
    assert classify(ProviderResult(False, error_class="timeout"), LIMITS, AUTH) == "timeout"
    assert classify(ProviderResult(False, error_class="exit_code", raw_stderr="x"), LIMITS, AUTH) == "exit_code"


def test_never_a_paid_api(settings_factory):
    s = settings_factory(AI_PROVIDERS="openai,anthropic,api,claude,codex,gemini,command")
    names = [p.name for p in build_providers(s)]
    assert names == ["codex", "gemini"]       # 'command' needs AI_COMMAND_TEMPLATE; API names are ignored
    s2 = settings_factory(AI_PROVIDERS="command", AI_COMMAND_TEMPLATE="antigravity exec --json")
    p = build_providers(s2)
    assert [x.name for x in p] == ["command"] and p[0].template == ["antigravity", "exec", "--json"]


# ------------------------------------------------------------------ providers
def test_codex_command_flags(tmp_path):
    p = CodexProvider(model="gpt-5-codex", reasoning="medium")
    cmd = p.command(tmp_path, tmp_path / "s.json", tmp_path / "o.json")
    assert cmd[:2] == ["codex", "exec"] and cmd[-1] == "-"
    assert "--skip-git-repo-check" in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--output-schema") + 1] == str(tmp_path / "s.json")
    assert cmd[cmd.index("-o") + 1] == str(tmp_path / "o.json")
    assert cmd[cmd.index("-m") + 1] == "gpt-5-codex"
    assert cmd[cmd.index("-c") + 1] == 'model_reasoning_effort="medium"'
    assert "-m" not in CodexProvider(model="").command(tmp_path, tmp_path / "s", tmp_path / "o")


def test_gemini_command():
    cmd = GeminiProvider().command()
    assert cmd[0] == "gemini" and cmd[cmd.index("-p") + 1] and cmd[cmd.index("--output-format") + 1] == "json"
    assert "-m" not in cmd
    assert GeminiProvider(model="gemini-2.5-pro").command()[-2:] == ["-m", "gemini-2.5-pro"]


def test_unwrap_envelope():
    r = unwrap_envelope(ProviderResult(True, text=json.dumps({"session_id": "x", "response": '{"ok": true}'})))
    assert r.ok and r.text == '{"ok": true}'
    e = unwrap_envelope(ProviderResult(False, error_class="exit_code", raw_stdout=json.dumps(
        {"error": {"type": "Error", "message": "Quota exceeded for this model"}})))
    assert not e.ok and "Quota exceeded" in e.error and "Quota exceeded" in e.raw_stderr
    plain = unwrap_envelope(ProviderResult(True, text='{"ok": true}'))
    assert plain.text == '{"ok": true}'


def _script(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(f"#!{sys.executable}\n{body}\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


ENV_DUMP = """
import json, os, sys
sys.stdin.read()
inner = json.dumps({"ok": True})
print(json.dumps({"response": inner, "env": sorted(os.environ), "cwd": os.getcwd(), "files": os.listdir(".")}))
"""


def test_command_provider_subprocess_and_env_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("GHL_TOKEN", "pit-secret")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "shh")
    cli = _script(tmp_path, "fakecli", ENV_DUMP)
    prov = CommandProvider([str(cli)])
    res = prov.run("hello", SCHEMA, timeout_s=20)
    assert res.ok and res.text == '{"ok": true}'
    dump = json.loads(res.raw_stdout)
    assert "DATABASE_URL" not in dump["env"] and "GHL_TOKEN" not in dump["env"]
    assert "SHOPIFY_CLIENT_SECRET" not in dump["env"]
    assert dump["files"] == []                      # a fresh, empty working directory
    assert not Path(dump["cwd"]).exists()           # removed after the call
    r = runner(prov).run_json("write", "hello", SCHEMA)
    assert r.ok and r.data == {"ok": True}


def test_command_provider_timeout(tmp_path):
    cli = _script(tmp_path, "slowcli", "import time, sys\nsys.stdin.read()\ntime.sleep(5)")
    res = CommandProvider([str(cli)]).run("x", SCHEMA, timeout_s=1)
    assert not res.ok and res.error_class == "timeout"
    r = runner(CommandProvider([str(cli)]), FakeProvider("b", ok)).run_json("write", "x", SCHEMA, timeout_s=1)
    assert r.ok and r.provider == "b"


def test_command_provider_missing_binary():
    res = CommandProvider(["/nonexistent/cli-xyz"]).run("x", SCHEMA, timeout_s=5)
    assert not res.ok and "not found" in res.error
    with pytest.raises(ValueError):
        CommandProvider([])


CODEX_FAKE = """
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    print("Logged in using ChatGPT")
    sys.exit(0)
prompt = sys.stdin.read()
out = args[args.index("-o") + 1]
schema = json.load(open(args[args.index("--output-schema") + 1]))
info = {"ok": True}
assert args[0] == "exec" and args[-1] == "-" and prompt == "PROMPT"
assert os.environ.get("CODEX_HOME") == os.environ["EXPECT_HOME"] if "EXPECT_HOME" in os.environ else True
assert "DATABASE_URL" not in os.environ and "GHL_TOKEN" not in os.environ
assert schema["required"] == ["ok"]
open(out, "w").write(json.dumps(info))
print("some progress text on stdout")
"""


def test_codex_provider_with_fake_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("GHL_TOKEN", "pit-secret")
    cli = _script(tmp_path, "codex", CODEX_FAKE)
    prov = CodexProvider(binary=str(cli), codex_home=str(tmp_path / "home"))
    res = prov.run("PROMPT", SCHEMA, timeout_s=20)
    assert res.ok, res.raw_stderr
    assert res.text == '{"ok": true}'       # read from the -o file, not stdout
    r = runner(prov).run_json("write", "PROMPT", SCHEMA)
    assert r.ok and r.provider == "codex"


def test_codex_usage_limit_exit(tmp_path):
    cli = _script(tmp_path, "codex", "import sys\nsys.stdin.read()\nsys.stderr.write('ERROR: usage limit reached')\n"
                                       "sys.exit(1)")
    st = MemoryState()
    r = runner(CodexProvider(binary=str(cli)), state=st).run_json("write", "x", SCHEMA)
    assert not r.ok and r.error_class == "all_down" and st.down_until("codex") is not None


def test_codex_not_logged_in_is_auth_and_fails_fast(tmp_path):
    cli = _script(tmp_path, "codex", "import sys\nif sys.argv[1:3] == ['login', 'status']:\n"
                                       "    print('Not logged in'); sys.exit(1)\n"
                                       "import time\ntime.sleep(30)\n")
    st = MemoryState()
    r = runner(CodexProvider(binary=str(cli)), state=st).run_json("write", "x", SCHEMA, timeout_s=20)
    assert not r.ok and r.error_class == "all_down" and st.down_until("codex") is not None
    assert r.attempts[0]["error_class"] == "auth"
