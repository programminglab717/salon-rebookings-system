"""AI runner: provider chain, cooldowns, JSON extraction + schema validation, call log.

    run_json(task, prompt, schema, *, timeout_s=240) -> RunResult

- Tries providers in order. Moves on after: non-zero exit, timeout, non-JSON output, JSON failing the schema
  (after ONE retry on the same provider), or a usage-limit/auth message.
- Usage-limit or auth failure -> provider marked down for AI_COOLDOWN_MIN (growth.ai_provider_state).
- All providers down -> RunResult(ok=False, error_class='all_down'). Never a pay-per-token API.
- One AI call at a time (process-wide lock).
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol

import jsonschema

from .providers import Provider, ProviderResult

_AI_LOCK = threading.Lock()


@dataclass
class RunResult:
    ok: bool
    data: Any = None
    provider: str | None = None
    duration_ms: int = 0
    error: str | None = None
    error_class: str | None = None   # all_down | all_failed | no_providers
    attempts: list[dict[str, Any]] = field(default_factory=list)


class StateStore(Protocol):
    def down_until(self, provider: str) -> datetime | None: ...
    def mark_down(self, provider: str, until: datetime, error: str) -> None: ...
    def mark_ok(self, provider: str) -> None: ...


class CallLog(Protocol):
    def log(self, row: dict[str, Any]) -> None: ...


class MemoryState:
    def __init__(self) -> None:
        self.state: dict[str, dict[str, Any]] = {}

    def down_until(self, provider: str) -> datetime | None:
        return (self.state.get(provider) or {}).get("down_until")

    def mark_down(self, provider: str, until: datetime, error: str) -> None:
        self.state[provider] = {"down_until": until, "last_error": error}

    def mark_ok(self, provider: str) -> None:
        if provider in self.state:
            self.state[provider]["down_until"] = None


class MemoryLog:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def log(self, row: dict[str, Any]) -> None:
        self.rows.append(row)


class DbState:
    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def down_until(self, provider: str) -> datetime | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT down_until FROM growth.ai_provider_state WHERE provider = %s", (provider,))
            r = cur.fetchone()
        return (r or {}).get("down_until") if r else None

    def mark_down(self, provider: str, until: datetime, error: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO growth.ai_provider_state (provider, down_until, last_error, updated_at)
                           VALUES (%s, %s, %s, now())
                           ON CONFLICT (provider) DO UPDATE SET down_until = EXCLUDED.down_until,
                             last_error = EXCLUDED.last_error, updated_at = now()""", (provider, until, error[:300]))

    def mark_ok(self, provider: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO growth.ai_provider_state (provider, down_until, last_error, updated_at)
                           VALUES (%s, NULL, NULL, now())
                           ON CONFLICT (provider) DO UPDATE SET down_until = NULL, updated_at = now()""", (provider,))


class DbLog:
    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def log(self, row: dict[str, Any]) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO growth.ai_calls (task, provider, ok, duration_ms, error_class, items,
                             prompt_chars, output_chars, prompt_sha, prompt_text, output_text)
                           VALUES (%(task)s, %(provider)s, %(ok)s, %(duration_ms)s, %(error_class)s, %(items)s,
                             %(prompt_chars)s, %(output_chars)s, %(prompt_sha)s, %(prompt_text)s, %(output_text)s)""",
                        row)


def extract_json(text: str) -> Any:
    """Parse the model text as JSON; else the first '{' to the last '}'."""
    t = (text or "").strip()
    if not t:
        raise ValueError("empty output")
    try:
        return json.loads(t)
    except ValueError:
        pass
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in output")
    return json.loads(t[a:b + 1])


def classify(res: ProviderResult, limit_patterns: tuple[str, ...], auth_patterns: tuple[str, ...]) -> str:
    if res.error_class == "timeout":
        return "timeout"
    blob = f"{res.error or ''}\n{res.raw_stderr}\n{res.raw_stdout}".lower()
    if any(p and p in blob for p in limit_patterns):
        return "usage_limit"
    if any(p and p in blob for p in auth_patterns):
        return "auth"
    return res.error_class or "other"


class AiRunner:
    def __init__(self, providers: list[Provider], *, state: StateStore | None = None, log: CallLog | None = None,
                 cooldown_min: int = 60, limit_patterns: tuple[str, ...] = (), auth_patterns: tuple[str, ...] = (),
                 log_text: bool = True, timeout_s: int = 240,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.providers = providers
        self.state = state or MemoryState()
        self.calllog = log or MemoryLog()
        self.cooldown = timedelta(minutes=cooldown_min)
        self.limit_patterns = limit_patterns
        self.auth_patterns = auth_patterns
        self.log_text = log_text
        self.timeout_s = timeout_s
        self.now = now

    @classmethod
    def from_settings(cls, settings: Any, providers: list[Provider], *, conn: Any | None = None,
                      now: Callable[[], datetime] | None = None) -> "AiRunner":
        return cls(providers, state=DbState(conn) if conn is not None else MemoryState(),
                   log=DbLog(conn) if conn is not None else MemoryLog(), cooldown_min=settings.AI_COOLDOWN_MIN,
                   limit_patterns=settings.AI_LIMIT_PATTERNS, auth_patterns=settings.AI_AUTH_PATTERNS,
                   log_text=settings.AI_LOG_TEXT, timeout_s=settings.AI_TIMEOUT_S,
                   now=now or (lambda: datetime.now(timezone.utc)))

    def all_down(self) -> bool:
        now = self.now()
        return bool(self.providers) and all((self.state.down_until(p.name) or now) > now for p in self.providers)

    def run_json(self, task: str, prompt: str, schema: dict[str, Any], *, timeout_s: int | None = None,
                 items: int | None = None) -> RunResult:
        with _AI_LOCK:
            return self._run(task, prompt, schema, timeout_s or self.timeout_s, items)

    def _run(self, task: str, prompt: str, schema: dict[str, Any], timeout_s: int, items: int | None) -> RunResult:
        if not self.providers:
            return RunResult(False, error="no AI providers configured", error_class="no_providers")
        attempts: list[dict[str, Any]] = []
        sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        for p in self.providers:
            now = self.now()
            du = self.state.down_until(p.name)
            if du and du > now:
                attempts.append({"provider": p.name, "skipped": "cooldown"})
                continue
            err_class: str | None = None
            for attempt in (1, 2):
                res = p.run(prompt, schema, timeout_s)
                data, err_class, err = None, None, None
                if res.ok:
                    try:
                        data = extract_json(res.text)
                        jsonschema.validate(data, schema)
                    except jsonschema.ValidationError as e:
                        err_class, err = "schema", f"schema: {e.message[:200]}"
                    except ValueError as e:
                        err_class, err = "bad_json", f"bad json: {str(e)[:200]}"
                    if err_class and any(x in (res.raw_stderr or "").lower() for x in self.limit_patterns):
                        err_class = "usage_limit"
                else:
                    err_class, err = classify(res, self.limit_patterns, self.auth_patterns), res.error
                self._log(task, p.name, err_class is None, res, err_class, items, prompt, sha)
                attempts.append({"provider": p.name, "attempt": attempt, "ok": err_class is None,
                                 "error_class": err_class, "error": (err or "")[:200] or None})
                if err_class is None:
                    self.state.mark_ok(p.name)
                    return RunResult(True, data=data, provider=p.name, duration_ms=res.duration_ms, attempts=attempts)
                if err_class in ("bad_json", "schema") and attempt == 1:
                    continue  # one retry on the same provider
                break
            if err_class in ("usage_limit", "auth"):
                self.state.mark_down(p.name, self.now() + self.cooldown, err_class)
        if self.all_down():
            return RunResult(False, error="all AI providers are down", error_class="all_down", attempts=attempts)
        return RunResult(False, error="every AI provider failed this call", error_class="all_failed",
                         attempts=attempts)

    def _log(self, task: str, provider: str, ok: bool, res: ProviderResult, err_class: str | None,
             items: int | None, prompt: str, sha: str) -> None:
        try:
            self.calllog.log({
                "task": task, "provider": provider, "ok": ok, "duration_ms": res.duration_ms,
                "error_class": err_class, "items": items, "prompt_chars": len(prompt),
                "output_chars": len(res.text or res.raw_stdout or ""), "prompt_sha": sha,
                "prompt_text": prompt if self.log_text else None,
                "output_text": (res.text or res.raw_stdout or None) if self.log_text else None,
            })
        except Exception:  # logging must never break a run
            pass
