"""Settings: defaults YAML -> env -> growth.settings (later wins), as one typed object.

Loaded at the start of every job, so a dashboard change applies on the next run without a restart.

SEND_MODE is special: the env value is a *floor*. The effective mode is ``live`` only if the env says
``live`` AND the merged defaults/DB value says ``live`` (10-deployment.md).
"""

from __future__ import annotations

import os
from datetime import time
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

_YES = {"yes", "y", "true", "1", "on"}
_NO = {"no", "n", "false", "0", "off", ""}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Hard limit in code: nothing is ever sent outside 09:00-20:00 LA, whatever the settings say (02).
HARD_SEND_START = time(9, 0)
HARD_SEND_END = time(20, 0)

# Infrastructure / secret env vars. They are never stored in growth.settings and never logged.
ENV_ONLY = (
    "DATABASE_URL",
    "ACUITY_USER_ID",
    "ACUITY_API_KEY",
    "GHL_TOKEN",
    "GHL_LOCATION_ID",
    "REACHINBOX_API_KEY",
    "SHOPIFY_STORE_DOMAIN",
    "SHOPIFY_CLIENT_ID",
    "SHOPIFY_CLIENT_SECRET",
    "LOG_LEVEL",
    "CODEX_HOME",
    "GEMINI_CLI_HOME",
    "HQ_DATA_DIR",
)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    return Path(os.environ.get("HQ_CONFIG_DIR") or repo_root() / "config")


def _to_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _YES:
        return True
    if s in _NO:
        return False
    raise ValueError(f"expected yes/no, got {v!r}")


def _to_time(v: Any) -> time:
    if isinstance(v, time):
        return v
    hh, mm = str(v).strip().split(":")
    return time(int(hh), int(mm))


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    # mode / switches
    SEND_MODE: Literal["shadow", "live"] = "shadow"  # EFFECTIVE mode (env floor applied)
    EMAIL_ENABLED: bool = True
    VARIANT_A_ENABLED: bool = True
    VARIANT_B_ENABLED: bool = True
    FEATURED_ENABLED: bool = True
    ALLOW_UNCONFIRMED_STAGES: bool = False

    # segments
    RECENT_MAX_DAYS: int = 90
    WINBACK_MAX_DAYS: int = 365
    WINBACK_FALLBACK_SERVICE: int = 73797595

    # cadence
    TOUCH2_DELAY_DAYS: int = 6
    REST_DAYS: int = 30
    FEATURED_MIN_GAP_DAYS: int = 21
    MAX_CYCLES_PER_180D: int = 3
    DORMANT_DAYS: int = 180
    ATTRIBUTION_DAYS: int = 21
    MAX_POSTPONE_DAYS: int = 10
    TOUCH2_MAX_POSTPONE_DAYS: int = 4
    REPICK_AFTER_DISCARD_DAYS: int = 7
    WINBACK_REPEAT_DAYS: int = 180

    # throttles
    MAX_NEW_CYCLES_PER_DAY: int = 40
    MAX_SMS_PER_DAY: int = 60
    MAX_SENDS_PER_TICK: int = 8
    SEND_DAYS: tuple[str, ...] = ("Tue", "Wed", "Thu", "Fri", "Sat")
    SEND_START: time = time(10, 30)
    SEND_END: time = time(18, 0)

    # contact policy
    SMS_MAX_PER_7_DAYS: int = 2
    OTHER_FLOW_GAP_DAYS: int = 3
    RECENT_IG_DAYS: int = 3
    OPEN_ISSUE_DAYS: int = 30
    MAINT_QUIET_DAYS: int = 30
    NO_SHOW_QUIET_DAYS: int = 90
    RECENT_CANCEL_DAYS: int = 7
    CONSENT_MAX_AGE_DAYS: int = 14
    ALLOW_INTL_SMS: bool = False
    EXCLUDE_CONTACTS: tuple[str, ...] = ()
    EXCLUDE_EMAIL_DOMAINS: tuple[str, ...] = ("hairqueenla.com", "hairqueenla.online")
    SYNC_FRESH_MINUTES: int = 60
    ACUITY_PHONE_FILTER: bool = False

    # channels
    REACHINBOX_CAMPAIGN_ID: str = "SET_ME"
    GHL_TAG: str = "salon-rebooking"

    # win-back offer
    WINBACK_OFFER_ENABLED: bool = False
    WINBACK_OFFER_TEXT: str = ""
    WINBACK_OFFER_CODE: str = ""
    WINBACK_OFFER_TERMS: str = ""

    # AI
    AI_PROVIDERS: tuple[str, ...] = ("codex", "gemini")
    AI_BATCH_SIZE: int = 10
    AI_MAX_ATTEMPTS: int = 2
    AI_COOLDOWN_MIN: int = 60
    AI_TIMEOUT_S: int = 240
    AI_REVIEW_TOUCH2: bool = True
    AI_LOG_TEXT: bool = True
    AI_SPLIT_ON_BAD_BATCH: bool = True
    CODEX_MODEL: str = ""
    CODEX_REASONING: str = "medium"
    GEMINI_MODEL: str = ""
    AI_LIMIT_PATTERNS: tuple[str, ...] = ("usage limit", "rate limit", "quota", "too many requests", "429", "exceeded")
    AI_AUTH_PATTERNS: tuple[str, ...] = ("log in", "login", "not logged in", "not authenticated", "authentication",
                                         "auth method", "unauthorized", "401", "expired")
    AI_COMMAND_TEMPLATE: tuple[str, ...] = ()  # CommandProvider ("command" in AI_PROVIDERS); empty = not configured
    TEMPLATE_FALLBACK: bool = False

    # writing
    STYLIST_NAMES: tuple[str, ...] = ("Nicole", "Tristan", "Tristian", "Mia", "Jade", "Erica", "Bree", "Kai", "Michael")

    # misc
    TRACE_ENABLED: bool = False

    # ---- validators ----
    @field_validator(
        "EMAIL_ENABLED", "VARIANT_A_ENABLED", "VARIANT_B_ENABLED", "FEATURED_ENABLED", "ALLOW_UNCONFIRMED_STAGES",
        "ALLOW_INTL_SMS", "WINBACK_OFFER_ENABLED", "AI_REVIEW_TOUCH2", "AI_LOG_TEXT", "TEMPLATE_FALLBACK",
        "ACUITY_PHONE_FILTER", "AI_SPLIT_ON_BAD_BATCH", "TRACE_ENABLED", mode="before",
    )
    @classmethod
    def _bool(cls, v: Any) -> bool:
        return _to_bool(v)

    @field_validator("SEND_START", "SEND_END", mode="before")
    @classmethod
    def _time(cls, v: Any) -> time:
        return _to_time(v)

    @field_validator("SEND_DAYS", mode="before")
    @classmethod
    def _days(cls, v: Any) -> tuple[str, ...]:
        items = v if isinstance(v, (list, tuple)) else str(v).split(",")
        out = []
        for d in items:
            d = str(d).strip()[:3].title()
            if not d:
                continue
            if d not in DAY_NAMES:
                raise ValueError(f"unknown day {d!r}")
            out.append(d)
        return tuple(out)

    @field_validator("EXCLUDE_CONTACTS", "EXCLUDE_EMAIL_DOMAINS", "AI_PROVIDERS", "STYLIST_NAMES", mode="before")
    @classmethod
    def _csv(cls, v: Any) -> tuple[str, ...]:
        items = v if isinstance(v, (list, tuple)) else str(v or "").split(",")
        return tuple(s.strip() for s in items if str(s).strip())

    @field_validator("AI_LIMIT_PATTERNS", "AI_AUTH_PATTERNS", mode="before")
    @classmethod
    def _pipe(cls, v: Any) -> tuple[str, ...]:
        items = v if isinstance(v, (list, tuple)) else str(v or "").split("|")
        return tuple(s.strip().lower() for s in items if str(s).strip())

    @field_validator("AI_COMMAND_TEMPLATE", mode="before")
    @classmethod
    def _cmd(cls, v: Any) -> tuple[str, ...]:
        if isinstance(v, (list, tuple)):
            return tuple(str(s) for s in v)
        import shlex

        return tuple(shlex.split(str(v or "")))

    @field_validator("WINBACK_OFFER_CODE", mode="before")
    @classmethod
    def _code(cls, v: Any) -> str:
        return str(v or "").strip().upper()

    # ---- helpers ----
    @property
    def live(self) -> bool:
        return self.SEND_MODE == "live"

    @property
    def email_configured(self) -> bool:
        cid = (self.REACHINBOX_CAMPAIGN_ID or "").strip()
        return self.EMAIL_ENABLED and bool(cid) and cid.upper() != "SET_ME"

    @property
    def send_start_effective(self) -> time:
        return max(self.SEND_START, HARD_SEND_START)

    @property
    def send_end_effective(self) -> time:
        return min(self.SEND_END, HARD_SEND_END)


def load_defaults(path: Path | None = None) -> dict[str, Any]:
    p = path or config_dir() / "settings.defaults.yaml"
    with open(p, encoding="utf-8") as f:
        return dict(yaml.safe_load(f) or {})


def resolve(defaults: dict[str, Any], env: dict[str, str], db: dict[str, str]) -> Settings:
    """Merge the three layers. Pure, so it can be tested without a database."""
    merged: dict[str, Any] = dict(defaults)
    keys = set(Settings.model_fields)
    for k, v in env.items():
        if k in keys and k != "SEND_MODE":
            merged[k] = v
    for k, v in db.items():
        if k in keys:
            merged[k] = v
    # SEND_MODE: env is the floor (kill switch). Missing env = shadow.
    env_mode = str(env.get("SEND_MODE", "shadow")).strip().lower()
    cfg_mode = str(merged.get("SEND_MODE", "shadow")).strip().lower()
    merged["SEND_MODE"] = "live" if (env_mode == "live" and cfg_mode == "live") else "shadow"
    return Settings(**{k: v for k, v in merged.items() if k in keys})


def load(conn: Any | None = None, env: dict[str, str] | None = None) -> Settings:
    """Load settings; ``conn`` (psycopg) adds the growth.settings overrides."""
    db: dict[str, str] = {}
    if conn is not None:
        with conn.cursor() as cur:
            cur.execute("SELECT key, value FROM growth.settings")
            for row in cur.fetchall():
                k = row["key"] if isinstance(row, dict) else row[0]
                v = row["value"] if isinstance(row, dict) else row[1]
                db[k] = v
    return resolve(load_defaults(), dict(os.environ if env is None else env), db)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def data_dir() -> Path:
    return Path(os.environ.get("HQ_DATA_DIR", "/data"))
