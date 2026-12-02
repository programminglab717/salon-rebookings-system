"""Deterministic fake AI for the dry run and tests: writes rule-following drafts from the facts, and a reviewer
that passes them. It reads the same prompts the real CLIs get, so the whole graph is exercised.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ...ai.providers import FakeProvider


def _items(prompt: str) -> list[dict[str, Any]]:
    i = prompt.find("ITEMS:")
    j = prompt.find("[", i)
    arr, _ = json.JSONDecoder().raw_decode(prompt[j:])
    return arr


def _pick(seed: str, options: list[str]) -> str:
    h = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    return options[h % len(options)]


def _ago(lv: dict[str, Any]) -> str:
    w, m = int(lv.get("weeks_ago") or 0), int(lv.get("months_ago") or 0)
    if w < 10:
        return f"about {max(w, 1)} week{'s' if max(w, 1) != 1 else ''}"
    return f"about {m} months" if m >= 2 else "a few months"


def _budget(sms: str) -> int:
    """Length the way the writer prompt counts it: [BOOKING_LINK] = 50 characters."""
    return len(sms.replace("[BOOKING_LINK]", "x" * 50))


def write_item(f: dict[str, Any]) -> dict[str, Any]:
    name = (f.get("client") or {}).get("first_name")
    lv = f.get("last_visit") or {}
    rec = f.get("recommend") or {}
    offer = f.get("offer")
    openings = (f.get("openings") or {}).get("text")
    occ = f.get("occasion")
    feat = (f.get("featured") or {}).get("angle")
    had = lv.get("family_label") or lv.get("service") or "visit"
    svc, price = rec.get("service"), rec.get("price_text")
    seed = f"{name}|{svc}|{f.get('touch')}|{f.get('id')}"
    greet_sms = f"Hi {name}!" if name else "Hi!"
    out: dict[str, Any] = {"id": f["id"], "sms": None, "email_subject": None, "email_body": None}
    ctype = f.get("cycle_type")
    usual = rec.get("is_their_usual")
    offer_txt = ""
    if offer:
        offer_txt = f" {offer['text']}" + (f" with code {offer['code']}" if offer.get("code") else "")
        offer_txt = offer_txt.rstrip(".") + "."
        if offer.get("terms"):
            offer_txt += f" ({offer['terms']})"

    if "sms" in f.get("channels", []):
        if int(f.get("touch") or 1) == 2:
            lead = _pick(seed, ["just a quick follow-up:", "one more note:", "a friendly reminder:"])
            sms = (f"Hair Queen LA: Hi {name}, {lead} " if name else f"Hair Queen LA: Hi! {lead.capitalize()} ")
            sms += f"{svc} ({price}) is easy to book here: [BOOKING_LINK] Reply STOP to end"
        else:
            if ctype == "winback":
                body = (f"It's been {_ago(lv)} since your {had} with us. Welcome back:"
                        f"{offer_txt} " if offer else f"It's been {_ago(lv)} since your {had} with us. ")
                body += f"Come in for a {svc} ({price})" + ("" if usual else ", a nice pick for you") + "."
            elif ctype == "featured":
                theme = f"{occ['name']} is coming up. " if occ else (f"{feat}. " if feat else "")
                body = f"{theme}Our {svc} ({price}) is a fresh idea after your {had}.{offer_txt}"
            else:
                why = rec.get("why")
                body = (f"It's been {_ago(lv)} since your {had}, a good time for a {svc} ({price})"
                        + (f", since {why}." if why and len(why) < 70 else ".") + offer_txt)
            if openings:
                body += f" We have {openings}."
            book = _pick(seed, ["Book here:", "Book anytime:", "Here's the link:"])
            sms = f"Hair Queen LA: {greet_sms} {body.strip()} {book} [BOOKING_LINK] Reply STOP to end"
            if _budget(sms) > 270:
                sms = (f"Hair Queen LA: {greet_sms} It's been {_ago(lv)} since your {had}. "
                       f"Book a {svc} ({price}) here:{offer_txt} [BOOKING_LINK] Reply STOP to end")
        out["sms"] = " ".join(sms.split())

    if "email" in f.get("channels", []):
        subj_name = f", {name}" if name else ""
        if ctype == "winback":
            subject = f"Welcome back to Hair Queen LA{subj_name}"
        elif ctype == "featured":
            subject = f"An idea for your next visit{subj_name}"
        else:
            subject = f"Time to refresh your {had}{subj_name}"
        if len(subject) > 60:
            subject = subject[:57].rstrip(" ,") + "..."
        opener = f"Hi {name}," if name else "Hi there,"
        p1 = (f"It's been {_ago(lv)} since your {lv.get('service') or had} with us"
              + (f" on {lv['date_text']}." if lv.get("date_text") else "."))
        if rec.get("why"):
            p1 += f" {rec['why'][0].upper()}{rec['why'][1:]}."
        elif occ:
            p1 += f" With {occ['name']} coming up, it could be a good moment for a new look."
        elif feat:
            p1 += f" This week's theme: {feat}."
        p2 = (f"Our {svc} is {price}" + ("" if usual else ", and we think it would suit you") + ".")
        if offer:
            p2 += f"{offer_txt}"
        if openings:
            p2 += f" We have {openings}."
        p2 += " You can book here: [BOOKING_LINK]"
        p3 = _pick(seed, ["We'd love to see you again soon.", "We look forward to seeing you.",
                          "It would be great to have you back in the chair."])
        body = f"{opener}\n\n{p1}\n\n{p2}\n\n{p3}"
        if len(body.split()) < 50:
            p3 = "Whenever you are ready, our team is happy to help you choose the look that fits you best. " + p3
            body = f"{opener}\n\n{p1}\n\n{p2}\n\n{p3}"
        out["email_subject"] = subject
        out["email_body"] = body
    return out


def responder(prompt: str, schema: dict[str, Any]) -> str:
    items = _items(prompt)
    if prompt.lstrip().startswith("You check marketing messages"):
        return json.dumps({"items": [{"id": it["id"], "verdict": "pass", "problems": [], "accuracy": 5,
                                      "relevance": 5, "tone": 5} for it in items]})
    return json.dumps({"items": [write_item(it) for it in items]})


def fake_provider(name: str = "fake") -> FakeProvider:
    return FakeProvider(name, responder)
