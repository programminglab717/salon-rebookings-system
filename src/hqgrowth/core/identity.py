"""Identity rules shared by every flow: phone -> E.164, client_key, email and first-name cleaning.

client_key:
- E.164 phone when the record has a usable phone (US: +1 and 10 digits; international numbers are kept);
- otherwise ``email:<lower-case email>``;
- an email-only record whose email belongs to a phone-keyed client joins that client (see ``assign_keys``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
_NAME_TOKEN = re.compile(r"[A-Za-z'\-]+")
_TEST_NAMES = {
    "test", "testing", "tester", "demo", "sample", "asdf", "qwerty", "na", "n/a", "none", "null", "unknown",
    "client", "customer", "guest", "model", "xxx", "abc", "foo", "bar", "noname", "anonymous", "walkin", "walk-in",
}
_VOWELS = set("aeiouy")


@dataclass(frozen=True)
class Phone:
    e164: str
    is_us: bool


def normalize_phone(raw: str | None) -> Phone | None:
    """Return the E.164 phone, or None when the value is not a usable phone.

    US numbers: 10 digits, or 11 digits starting with 1, area code starting 2-9.
    International: a leading ``+`` and a country code other than 1, 8-15 digits in total.
    """
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    has_plus = s.startswith("+") or s.startswith("00")
    digits = re.sub(r"\D", "", s)
    if s.startswith("00"):
        digits = digits[2:]
    if not digits:
        return None
    if has_plus and not digits.startswith("1"):
        if 8 <= len(digits) <= 15:
            return Phone(e164="+" + digits, is_us=False)
        return None
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    if digits[0] in "01":
        return None
    return Phone(e164="+1" + digits, is_us=True)


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    e = str(raw).strip().lower()
    if not e or not _EMAIL_RE.match(e):
        return None
    return e


def clean_first_name(raw: str | None) -> str | None:
    """First token, letters plus ' and -, 2-20 characters, title-cased; None when it isn't usable."""
    if not raw:
        return None
    s = str(raw).strip().replace("’", "'")
    if not s:
        return None
    first = s.split()[0]
    first = first.strip(".,;:!?\"()")
    if not first or not _NAME_TOKEN.fullmatch(first):
        return None
    if not (2 <= len(first) <= 20):
        return None
    letters = re.sub(r"[^A-Za-z]", "", first)
    if len(letters) < 2:
        return None
    low = first.lower()
    if low in _TEST_NAMES or low.startswith("test"):
        return None
    if not (_VOWELS & set(letters.lower())):
        return None  # all consonants: initials like "JR", "KT" or keyboard noise
    if first.isupper() and len(letters) <= 2:
        return None  # initials "JD"
    return first.lower().title() if (first.isupper() or first.islower()) else _title_parts(first)


def _title_parts(s: str) -> str:
    """Keep inner capitals the person typed (``McKenzie``) but make the first letter of each part upper."""
    out = []
    for part in re.split(r"([-'])", s):
        if part in ("-", "'") or not part:
            out.append(part)
        else:
            out.append(part[0].upper() + part[1:])
    return "".join(out)


def client_key_for(phone: Phone | None, email: str | None) -> str | None:
    if phone:
        return phone.e164
    if email:
        return f"email:{email}"
    return None


def assign_keys(records: list[tuple[Phone | None, str | None]]) -> list[str | None]:
    """client_key per record, merging email-only records into the phone client that shares the email.

    When several phone clients share one email, the email-only record joins the phone seen LAST in the list
    (callers pass records in date order, so that's the most recent).
    """
    email_to_phone: dict[str, str] = {}
    for phone, email in records:
        if phone and email:
            email_to_phone[email] = phone.e164
    keys: list[str | None] = []
    for phone, email in records:
        if phone:
            keys.append(phone.e164)
        elif email and email in email_to_phone:
            keys.append(email_to_phone[email])
        else:
            keys.append(client_key_for(None, email))
    return keys


def sms_capable(phone: Phone | None, allow_intl: bool) -> bool:
    return bool(phone) and (phone.is_us or allow_intl)


def phone_from_key(key: str | None) -> str | None:
    return key if key and key.startswith("+") else None
