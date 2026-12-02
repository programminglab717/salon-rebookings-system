"""Logging with PII masking (build pack rule 6).

- Phones are shown as their last 4 digits, emails as ``***@domain``-free ``<email>``, tokens are removed.
- Message bodies never go to stdout: callers log ids and counts only. The filter is a safety net.
"""

from __future__ import annotations

import logging
import os
import re
import sys

_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 7+ digits possibly separated by spaces, dots, dashes, parentheses, optional leading +
_PHONE = re.compile(r"(?<![\w])\+?\d[\d\s().-]{6,}\d(?![\w])")
_BEARER = re.compile(r"(?i)(bearer\s+|token[\"'=:\s]+|api[_-]?key[\"'=:\s]+|secret[\"'=:\s]+|password[\"'=:\s]+)[^\s\"',}]+")


def last4(phone: str | None) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return f"…{digits[-4:]}" if digits else "-"


def _mask_phone(m: re.Match[str]) -> str:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if len(digits) < 7:
        return s
    # ISO dates / timestamps are not phones
    if re.search(r"\d{4}-\d{2}-\d{2}", s):
        return s
    return f"…{digits[-4:]}"


def mask(text: str) -> str:
    text = _BEARER.sub(lambda m: m.group(1) + "***", text)
    text = _EMAIL.sub("<email>", text)
    text = _PHONE.sub(_mask_phone, text)
    return text


class PiiFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call
            return True
        record.msg = mask(msg)
        record.args = None
        return True


_configured = False


def setup(level: str | None = None) -> None:
    global _configured
    root = logging.getLogger()
    lvl = (level or os.environ.get("LOG_LEVEL") or "INFO").upper()
    root.setLevel(lvl)
    if not _configured:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        h.addFilter(PiiFilter())
        root.addHandler(h)
        # quiet noisy libraries; httpx logs full URLs incl. query strings (emails, phones)
        for name in ("httpx", "httpcore", "apscheduler.executors.default"):
            logging.getLogger(name).setLevel(logging.WARNING)
        _configured = True
    for h in root.handlers:
        if not any(isinstance(f, PiiFilter) for f in h.filters):
            h.addFilter(PiiFilter())


def get(name: str) -> logging.Logger:
    return logging.getLogger(name)
