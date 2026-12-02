"""AI CLI providers. Each call runs in a fresh, empty temp directory with a minimal environment.

There is deliberately NO pay-per-token API provider (owner decision D8). The only providers are local CLIs
logged in with the owner's subscription accounts, plus the fake used by tests and the dry run.

Verified against the pinned versions (docs/BUILD_NOTES.md):
- codex-cli 0.173.0: ``codex exec [--skip-git-repo-check] [-s read-only] [--ephemeral] [--output-schema FILE]
  [-o FILE] [-m MODEL] [-c key=value] [-C DIR] [--color never] -`` (prompt on stdin with ``-``).
- gemini-cli 0.72.0: ``gemini -p <prompt> -o json [-m MODEL]``; stdin is prepended to the -p prompt; the JSON
  envelope is ``{session_id, response, stats, error?}``; ``GEMINI_CLI_HOME`` replaces the home directory.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# env vars passed through to the CLIs (network/proxy/locale only; never our secrets)
_PASS_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy",
             "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE")


@dataclass
class ProviderResult:
    ok: bool
    text: str = ""             # the model's final message (expected to be JSON)
    error_class: str | None = None   # timeout | exit_code | usage_limit | auth | other
    error: str | None = None
    duration_ms: int = 0
    raw_stdout: str = ""
    raw_stderr: str = ""


class Provider:
    name = "provider"
    structured = False  # True when the CLI enforces the JSON schema itself

    def run(self, prompt: str, schema: dict[str, Any], timeout_s: int) -> ProviderResult:  # pragma: no cover
        raise NotImplementedError

    def version_cmd(self) -> list[str] | None:
        return None


def _tmp_root() -> Path:
    root = Path(os.environ.get("HQ_DATA_DIR", "/data")) / "tmp"
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root
    except OSError:
        return Path(tempfile.gettempdir())


def _minimal_env(extra: dict[str, str]) -> dict[str, str]:
    env = {k: os.environ[k] for k in _PASS_ENV if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["NO_COLOR"] = "1"
    env["CI"] = "1"
    env.update(extra)
    return env


def _run(cmd: list[str], *, stdin: str, cwd: Path, env: dict[str, str], timeout_s: int) -> ProviderResult:
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, input=stdin, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as e:
        return ProviderResult(False, error_class="timeout", error=f"timed out after {timeout_s}s",
                              duration_ms=int((time.monotonic() - t0) * 1000),
                              raw_stderr=(e.stderr or "")[-2000:] if isinstance(e.stderr, str) else "")
    except FileNotFoundError:
        return ProviderResult(False, error_class="other", error=f"{cmd[0]} not found on PATH",
                              duration_ms=int((time.monotonic() - t0) * 1000))
    ms = int((time.monotonic() - t0) * 1000)
    if p.returncode != 0:
        return ProviderResult(False, error_class="exit_code", error=f"exit code {p.returncode}", duration_ms=ms,
                              raw_stdout=p.stdout[-4000:], raw_stderr=p.stderr[-4000:])
    return ProviderResult(True, text=p.stdout, duration_ms=ms, raw_stdout=p.stdout, raw_stderr=p.stderr[-4000:])


class CodexProvider(Provider):
    name = "codex"
    structured = True

    def __init__(self, *, binary: str = "codex", codex_home: str | None = None, model: str = "",
                 reasoning: str = "medium"):
        self.binary = binary
        self.codex_home = codex_home or os.environ.get("CODEX_HOME") or "/data/codex"
        self.model = model
        self.reasoning = reasoning

    def command(self, workdir: Path, schema_path: Path, out_path: Path) -> list[str]:
        cmd = [self.binary, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
               "--color", "never", "-C", str(workdir), "--output-schema", str(schema_path), "-o", str(out_path)]
        if self.model:
            cmd += ["-m", self.model]
        if self.reasoning:
            cmd += ["-c", f'model_reasoning_effort="{self.reasoning}"']
        cmd.append("-")
        return cmd

    def run(self, prompt: str, schema: dict[str, Any], timeout_s: int) -> ProviderResult:
        work = Path(tempfile.mkdtemp(prefix="codex-", dir=_tmp_root()))
        meta = Path(tempfile.mkdtemp(prefix="codex-meta-", dir=_tmp_root()))
        try:
            schema_path = meta / "schema.json"
            out_path = meta / "out.json"
            schema_path.write_text(json.dumps(schema))
            env = _minimal_env({"CODEX_HOME": self.codex_home, "HOME": str(work)})
            # Without a login, `codex exec` keeps reconnecting until the timeout (verified with 0.173.0), so check
            # the login first: a cheap local call that turns a missing login into an immediate 'auth' failure.
            st = _run([self.binary, "login", "status"], stdin="", cwd=work, env=env, timeout_s=30)
            if not st.ok and st.error_class != "timeout":
                return ProviderResult(False, error_class="auth", error="codex: not logged in",
                                      duration_ms=st.duration_ms, raw_stdout=st.raw_stdout, raw_stderr=st.raw_stderr)
            res = _run(self.command(work, schema_path, out_path), stdin=prompt, cwd=work, env=env,
                       timeout_s=timeout_s)
            if res.ok:
                res.text = out_path.read_text() if out_path.exists() else ""
            return res
        finally:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(meta, ignore_errors=True)

    def version_cmd(self) -> list[str]:
        return [self.binary, "--version"]


class GeminiProvider(Provider):
    name = "gemini"
    INSTRUCTION = ("Follow the instructions in the input above exactly. Reply with ONLY the JSON object, "
                   "no markdown fences, no commentary. Do not use any tools.")

    def __init__(self, *, binary: str = "gemini", home: str | None = None, model: str = ""):
        self.binary = binary
        self.home = home or os.environ.get("GEMINI_CLI_HOME") or "/data/gemini"
        self.model = model

    def command(self) -> list[str]:
        cmd = [self.binary, "-p", self.INSTRUCTION, "--output-format", "json"]
        if self.model:
            cmd += ["-m", self.model]
        return cmd

    def run(self, prompt: str, schema: dict[str, Any], timeout_s: int) -> ProviderResult:
        work = Path(tempfile.mkdtemp(prefix="gemini-", dir=_tmp_root()))
        try:
            # GOOGLE_GENAI_USE_GCA=true selects "Login with Google" (the cached OAuth login, no API key).
            env = _minimal_env({"GEMINI_CLI_HOME": self.home, "HOME": self.home, "GOOGLE_GENAI_USE_GCA": "true"})
            full = prompt + "\n\nJSON SCHEMA the reply must match:\n" + json.dumps(schema)
            res = _run(self.command(), stdin=full, cwd=work, env=env, timeout_s=timeout_s)
            if not res.ok and res.error == "exit code 41":   # gemini-cli FatalAuthenticationError
                res.error = "gemini: authentication failed (exit code 41)"
            return unwrap_envelope(res)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def version_cmd(self) -> list[str]:
        return [self.binary, "--version"]


def unwrap_envelope(res: ProviderResult) -> ProviderResult:
    """Gemini-style ``{"response": "...", "error": {...}}`` envelope -> the model text."""
    src = res.text if res.ok else res.raw_stdout
    try:
        env = json.loads(src) if src.strip().startswith("{") else None
    except ValueError:
        env = None
    if isinstance(env, dict) and ("response" in env or "error" in env):
        if env.get("error"):
            err = env["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return ProviderResult(False, error_class=res.error_class or "other", error=str(msg)[:300],
                                  duration_ms=res.duration_ms, raw_stdout=res.raw_stdout,
                                  raw_stderr=(res.raw_stderr + "\n" + str(msg))[-4000:])
        if res.ok:
            res.text = str(env.get("response") or "")
    return res


class CommandProvider(Provider):
    """Generic CLI (e.g. Antigravity if it gains a headless mode): prompt on stdin, output parsed like Gemini's."""

    name = "command"

    def __init__(self, template: list[str], *, home: str | None = None):
        if not template:
            raise ValueError("CommandProvider needs AI_COMMAND_TEMPLATE")
        self.template = list(template)
        self.home = home or str(Path(os.environ.get("HQ_DATA_DIR", "/data")) / "command")

    def run(self, prompt: str, schema: dict[str, Any], timeout_s: int) -> ProviderResult:
        work = Path(tempfile.mkdtemp(prefix="cmd-", dir=_tmp_root()))
        try:
            env = _minimal_env({"HOME": self.home})
            full = prompt + "\n\nJSON SCHEMA the reply must match:\n" + json.dumps(schema)
            return unwrap_envelope(_run(self.template, stdin=full, cwd=work, env=env, timeout_s=timeout_s))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def version_cmd(self) -> list[str]:
        return [self.template[0], "--version"]


class FakeProvider(Provider):
    """Scripted provider for tests and the dry run.

    ``responder(prompt, schema) -> str | ProviderResult`` decides each answer. A string is returned as the
    model text; raising ``TimeoutError`` simulates a timeout.
    """

    def __init__(self, name: str, responder: Callable[[str, dict[str, Any]], Any], structured: bool = True):
        self.name = name
        self.responder = responder
        self.structured = structured
        self.calls: list[str] = []

    def run(self, prompt: str, schema: dict[str, Any], timeout_s: int) -> ProviderResult:
        self.calls.append(prompt)
        try:
            out = self.responder(prompt, schema)
        except TimeoutError:
            return ProviderResult(False, error_class="timeout", error=f"timed out after {timeout_s}s")
        if isinstance(out, ProviderResult):
            return out
        return ProviderResult(True, text=out if isinstance(out, str) else json.dumps(out), duration_ms=1)


def build_providers(settings: Any) -> list[Provider]:
    out: list[Provider] = []
    for name in settings.AI_PROVIDERS:
        n = name.strip().lower()
        if n == "codex":
            out.append(CodexProvider(model=settings.CODEX_MODEL, reasoning=settings.CODEX_REASONING))
        elif n == "gemini":
            out.append(GeminiProvider(model=settings.GEMINI_MODEL))
        elif n in ("command", "antigravity") and settings.AI_COMMAND_TEMPLATE:
            out.append(CommandProvider(list(settings.AI_COMMAND_TEMPLATE)))
        # anything else (e.g. an API provider) is ignored on purpose: no pay-per-token APIs (D8)
    return out
