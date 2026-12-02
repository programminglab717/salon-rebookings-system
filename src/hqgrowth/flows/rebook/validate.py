"""Normalize and deterministically validate drafts (07 'Normalize' and 'Deterministic validation').

Validation runs on the text with the ``[BOOKING_LINK]`` placeholder (S2 counts it); length (S3) is checked
after substitution. Human-edited drafts that contain the real link are mapped back to the placeholder first.
Every failed check returns a plain-English problem string, prefixed with its check id.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

PLACEHOLDER = "[BOOKING_LINK]"
SMS_PREFIX = "Hair Queen LA: "
SMS_SUFFIX = "Reply STOP to end"
SMS_MAX = 306
SMS_MAX_TOUCH2 = 230

# ---------------------------------------------------------------- normalize
_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"',
                         "„": '"', "–": "-", "—": "-", "−": "-", " ": " ", " ": " ",
                         " ": " "})
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F"
    "\U0000200D\U000020E3\U0001F1E6-\U0001F1FF\U00002190-\U000021FF\U00002300-\U000023FF\U000025A0-\U000025FF"
    "\U00003030\U0000303D\U00003297\U00003299\U0000E000-\U0000F8FF]"
)


def normalize(text: str | None, *, sms: bool) -> str | None:
    if text is None:
        return None
    t = text.translate(_QUOTES).replace("…", "...")
    if sms:
        t = _EMOJI.sub("", t)
        t = re.sub(r"\s+", " ", t)
    else:
        # emails keep their line structure; emoji in the subject are a validation failure (E1)
        t = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in t.replace("\r\n", "\n").split("\n"))
        t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def to_placeholder(text: str | None, link: str) -> str | None:
    if text is None or not link:
        return text
    return text.replace(link, PLACEHOLDER)


def substitute(text: str | None, link: str) -> str | None:
    if text is None:
        return None
    return text.replace(PLACEHOLDER, link)


# ---------------------------------------------------------------- GSM-7
_GSM_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXT = set("^{}\\[~]|€\f")


def gsm7_length(text: str) -> int | None:
    """Septet count, or None if a character is outside GSM-7 (the SMS would go out as UCS-2)."""
    n = 0
    for ch in text:
        if ch in _GSM_BASIC:
            n += 1
        elif ch in _GSM_EXT:
            n += 2
        else:
            return None
    return n


def non_gsm_chars(text: str) -> list[str]:
    return sorted({ch for ch in text if ch not in _GSM_BASIC and ch not in _GSM_EXT})


# ---------------------------------------------------------------- context
@dataclass
class Context:
    facts: dict[str, Any]
    link: str
    service_names: list[str] = field(default_factory=list)   # all catalog display names + family labels
    stylist_names: list[str] = field(default_factory=list)
    featured_service: str | None = None
    recommend_family_label: str | None = None

    @property
    def first_name(self) -> str | None:
        return (self.facts.get("client") or {}).get("first_name")

    @property
    def offer(self) -> dict[str, Any] | None:
        return self.facts.get("offer")


_URL = re.compile(r"(https?://|www\.)\S*|\b[\w-]+\.(com|net|org|me|co|online)\b", re.I)
_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_GREETING = re.compile(r"\b(Hi|Hey|Hello|Dear|Hiya)\b[\s,]+([A-Z][A-Za-z'\-]*)")
_CODE_LIKE = re.compile(r"\b[A-Z]{3,}\d+\b")
_WEEKDAYS = re.compile(r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Mon|Tues?|Wed|Thurs?|Fri|"
                       r"Sat|Sun)\b\.?")
_MONTH_DAY = re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
                        r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b")
_OFFER_WORDS = re.compile(r"\b(discounts?|discounted|promos?|promotions?|promo code|coupons?|codes?|deals?|save|"
                          r"saving|savings|free)\b|%\s?off\b|\$\s?\d[\d,.]*\s+off\b", re.I)
_AVAIL_WORDS = re.compile(r"\b(this week|today|tomorrow|spots?|slots?|openings?|availability|available)\b", re.I)
_ALWAYS_URGENT = re.compile(r"\b(last chance|hurry|limited|ends soon|only a few|act now|don't wait|before it's gone)\b",
                            re.I)
_BANNED = re.compile(r"\b(miss you|missed you|too long|where have you been|guarantee[ds]?|best in|damage[- ]free|"
                     r"hair growth|no[- ]shows?|cancel\w*|automated)\b|#1\b", re.I)
_AI_WORD = re.compile(r"\bAI\b")
_CAPS = re.compile(r"\b[A-Z]{4,}\b")
_SIGNOFF = re.compile(r"^(best|love|xo|xoxo|thanks|thank you|cheers|warmly|sincerely|regards|kind regards)\b", re.I)
_WORD = re.compile(r"[a-z0-9$'\-]+")
GENERIC_LABELS = {"appointment"}


def _numbers(text: str | None) -> set[Decimal]:
    out: set[Decimal] = set()
    for m in list(_MONEY.finditer(text or "")) + list(_PCT.finditer(text or "")):
        try:
            out.add(Decimal(m.group(1).replace(",", "")))
        except InvalidOperation:
            pass
    return out


def words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def jaccard(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    if not wa and not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def sms_core(text: str) -> str:
    """The SMS without the fixed prefix/suffix and the link (used for similarity)."""
    t = text.replace(PLACEHOLDER, " ")
    if t.startswith(SMS_PREFIX.strip()):
        t = t[len(SMS_PREFIX.strip()):]
    t = t.replace(SMS_SUFFIX, " ")
    return t


def _mask(text: str, names: list[str]) -> str:
    for n in sorted({x for x in names if x}, key=len, reverse=True):
        text = re.sub(re.escape(n), lambda m: "#" * len(m.group(0)), text, flags=re.I)
    return text


# ---------------------------------------------------------------- checks on every text
def check_common(text: str, ctx: Context, where: str, *, is_sms: bool) -> list[str]:
    f = ctx.facts
    p: list[str] = []
    offer = ctx.offer
    rec = f.get("recommend") or {}
    lv = f.get("last_visit") or {}

    # A1 money and percentages
    allowed = _numbers(rec.get("price_text"))
    if offer:
        allowed |= _numbers(offer.get("text")) | _numbers(offer.get("terms"))
    for n in _numbers(text):
        if n not in allowed:
            src = "the price" if not offer else "the price or the offer"
            p.append(f"A1: {where} mentions the amount {n:g} ($ or %) which is not {src}"
                     + ("" if offer else " (no offer was given)"))

    # A2 offer words / codes (service names are masked: 'Bestie Deal' is a name, not a deal)
    masked = _mask(text, [rec.get("service"), lv.get("service"), ctx.featured_service])
    if not offer:
        m = _OFFER_WORDS.search(masked)
        if m:
            p.append(f"A2: {where} mentions '{m.group(0)}' but no offer was given")
    else:
        code = (offer.get("code") or "").strip()
        for tok in _CODE_LIKE.findall(masked):
            if tok != code:
                p.append(f"A2: {where} contains code '{tok}' but the offer code is '{code or 'none'}'")
        if not code and re.search(r"\bcodes?\b", masked, re.I):
            p.append(f"A2: {where} mentions a code but the offer has none")
        if code and code in masked and not re.search(rf"\b{re.escape(code)}\b", masked):
            p.append(f"A2: {where} has the code '{code}' glued to other text")

    # A3 services
    allowed_names = [rec.get("service"), lv.get("service"), lv.get("family_label"), ctx.featured_service,
                     ctx.recommend_family_label]
    # one pass over allowed + catalog names, longest first, masking each match, so that
    # "Wig Install & Makeup Combo" is matched as itself and never also as "Wig Install"
    allowed_low = {x.lower() for x in allowed_names if x}
    names = {n for n in ctx.service_names if n and n.lower() not in GENERIC_LABELS} | {x for x in allowed_names if x}
    rest = text
    for name in sorted(names, key=len, reverse=True):
        pat = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])", re.I)
        if pat.search(rest):
            if name.lower() not in allowed_low:
                p.append(f"A3: {where} mentions another service '{name}'; only recommend '{rec.get('service')}'")
            rest = pat.sub(lambda m: "#" * len(m.group(0)), rest)

    # A4 dates and urgency
    openings = (f.get("openings") or {}).get("text") or ""
    occ = f.get("occasion") or {}
    prev = f.get("previous_touch") or {}
    sources = " ".join([openings, occ.get("name") or "", occ.get("date_text") or "", lv.get("date_text") or "",
                        prev.get("sent_text") or ""]).lower()
    masked_dates = _mask(text, [occ.get("name") or ""])
    for m in _WEEKDAYS.finditer(masked_dates):
        w = m.group(1).lower()
        if w not in sources and not any(full.startswith(w) for full in re.findall(r"[a-z]+day", sources)):
            p.append(f"A4: {where} mentions '{m.group(0)}' which is not in the openings facts")
    for m in _MONTH_DAY.finditer(masked_dates):
        mon, day = m.group(1)[:3].lower(), m.group(2)
        if not re.search(rf"\b{mon}\w*\.?\s+{day}\b", sources):
            p.append(f"A4: {where} mentions the date '{m.group(0)}' which is not in the facts")
    if not openings:
        m = _AVAIL_WORDS.search(text)
        if m:
            p.append(f"A4: {where} mentions '{m.group(0)}' but no openings were given")
    m = _ALWAYS_URGENT.search(text)
    if m:
        p.append(f"A4: {where} uses urgency wording '{m.group(0)}'")

    # A5 banned
    first = ctx.first_name
    for name in ctx.stylist_names:
        if name and name != first and re.search(rf"\b{re.escape(name)}\b", text):
            p.append(f"A5: {where} mentions the stylist name '{name}'")
    m = _BANNED.search(text)
    if m:
        p.append(f"A5: {where} uses banned wording '{m.group(0)}'")
    if _AI_WORD.search(text):
        p.append(f"A5: {where} mentions 'AI'")
    code = ((offer or {}).get("code") or "").upper()
    for w in _CAPS.findall(text):
        if w not in ("STOP",) and w != code:
            p.append(f"A5: {where} has an ALL CAPS word '{w}'")
    return p


# ---------------------------------------------------------------- SMS / email
def check_sms(sms: str, ctx: Context) -> list[str]:
    p: list[str] = []
    touch = int(ctx.facts.get("touch") or 1)
    if not sms.startswith(SMS_PREFIX) or not sms.endswith(SMS_SUFFIX):
        p.append(f"S1: SMS must start with '{SMS_PREFIX.strip()}' and end with '{SMS_SUFFIX}'")
    n = sms.count(PLACEHOLDER)
    if n != 1:
        p.append(f"S2: SMS must contain [BOOKING_LINK] exactly once (found {n})")
    if _URL.search(sms.replace(PLACEHOLDER, " ")):
        p.append("S2: SMS contains a link or domain other than [BOOKING_LINK]")
    final = substitute(sms, ctx.link) or ""
    ln = gsm7_length(final)
    limit = SMS_MAX if touch == 1 else SMS_MAX_TOUCH2
    if ln is None:
        p.append(f"S3: SMS has characters outside GSM-7: {''.join(non_gsm_chars(final))!r}")
    elif ln > limit:
        p.append(f"S3: SMS is {ln} characters with the link; the limit is {limit}")
    p += _check_greeting(sms, ctx, "S4", "SMS")
    if sms.count("!") > 1:
        p.append("A5: SMS has more than one '!'")
    rec = (ctx.facts.get("recommend") or {}).get("service") or ""
    if rec and rec.lower() not in sms.lower():
        p.append(f"A3: SMS does not name the recommended service '{rec}'")
    p += check_common(sms, ctx, "SMS", is_sms=True)
    return p


def _check_greeting(text: str, ctx: Context, cid: str, where: str) -> list[str]:
    first = ctx.first_name
    p = []
    for m in _GREETING.finditer(text):
        word = m.group(2)
        if first:
            if word != first:
                p.append(f"{cid}: {where} greets '{word}' but the client's name is '{first}'")
        elif word.lower() != "there":
            p.append(f"{cid}: {where} greets '{word}' but no first name was given (use 'Hi!' or 'Hi there')")
    return p


def check_email(subject: str, body: str, ctx: Context) -> list[str]:
    p: list[str] = []
    first = ctx.first_name
    # E1
    if not (15 <= len(subject) <= 60):
        p.append(f"E1: email subject is {len(subject)} characters (15-60)")
    if _EMOJI.search(subject):
        p.append("E1: email subject has an emoji")
    if re.match(r"^\s*(re|fwd?)\s*:", subject, re.I):
        p.append("E1: email subject must not start with Re: or Fwd:")
    if PLACEHOLDER in subject or _URL.search(subject):
        p.append("E1: email subject must not contain a link")
    # E2
    wc = len(re.findall(r"\S+", body.replace(PLACEHOLDER, "link")))
    if not (40 <= wc <= 140):
        p.append(f"E2: email body is {wc} words (40-140)")
    opener = f"Hi {first}," if first else "Hi there,"
    if not body.startswith(opener):
        p.append(f"E2: email body must start with '{opener}'")
    n = body.count(PLACEHOLDER)
    if not (1 <= n <= 2):
        p.append(f"E2: email body must contain [BOOKING_LINK] once or twice (found {n})")
    if _URL.search(body.replace(PLACEHOLDER, " ")):
        p.append("E2: email body contains a link or domain other than [BOOKING_LINK]")
    rec = (ctx.facts.get("recommend") or {}).get("service") or ""
    if rec and rec.lower() not in body.lower():
        p.append(f"A3: email body does not name the recommended service '{rec}'")
    # E3
    paras = [x.strip() for x in re.split(r"\n\s*\n", body.strip()) if x.strip()]
    last = paras[-1] if paras else ""
    last_line = last.split("\n")[-1].strip()
    if _SIGNOFF.match(last) or _SIGNOFF.match(last_line) or re.search(r"hair queen la team", last, re.I):
        p.append("E3: email must not have a sign-off (the template adds it)")
    if re.search(r"reply\s+stop", body + " " + subject, re.I):
        p.append("E3: email must not say 'Reply STOP'")
    if (subject + body).count("!") > 2:
        p.append("A5: email has more than two '!'")
    p += _check_greeting(body, ctx, "E2", "email")
    p += check_common(subject, ctx, "email subject", is_sms=False)
    p += check_common(body, ctx, "email body", is_sms=False)
    return p


def validate_draft(draft: dict[str, Any], ctx: Context, channels: list[str]) -> list[str]:
    """All checks for one draft. ``draft`` = {sms, email_subject, email_body} in placeholder form."""
    p: list[str] = []
    if "sms" in channels:
        if not draft.get("sms"):
            p.append("S1: an SMS was required but none was written")
        else:
            p += check_sms(draft["sms"], ctx)
            prev = (ctx.facts.get("previous_touch") or {}).get("sms")
            if int(ctx.facts.get("touch") or 1) == 2 and prev:
                prev_ph = to_placeholder(prev, ctx.link) or ""
                j = jaccard(sms_core(draft["sms"]), sms_core(prev_ph))
                if j > 0.6:
                    p.append(f"T2: touch-2 SMS repeats the first message (similarity {j:.2f} > 0.60)")
    if "email" in channels:
        if not draft.get("email_subject") or not draft.get("email_body"):
            p.append("E2: an email was required but the subject or body is missing")
        else:
            p += check_email(draft["email_subject"], draft["email_body"], ctx)
    return list(dict.fromkeys(p))


def batch_warnings(sms_by_id: dict[str, str]) -> dict[str, list[str]]:
    """B1 (warning only): two SMS in a batch with Jaccard above 0.85."""
    out: dict[str, list[str]] = {}
    ids = [i for i, s in sms_by_id.items() if s]
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            j = jaccard(sms_core(sms_by_id[ids[a]]), sms_core(sms_by_id[ids[b]]))
            if j > 0.85:
                out.setdefault(ids[a], []).append(f"B1: very similar to another SMS in the batch ({j:.2f})")
                out.setdefault(ids[b], []).append(f"B1: very similar to another SMS in the batch ({j:.2f})")
    return out
