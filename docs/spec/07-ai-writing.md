# 07 · AI writing: facts, prompts, schemas, validation, examples

**Code decides; the AI writes.** For each message, the AI gets a **facts** object and returns the wording. Every draft passes:
1. a **deterministic validator** (code);
2. an **AI reviewer** (a second call).

A draft that fails either is rewritten once with the list of problems. If it fails again, it becomes `needs_review`, and a person approves, edits or discards it on the dashboard.

Prompt files live in `src/hqgrowth/ai/prompts/` (`writer.md`, `reviewer.md`, `rewrite.md`), so the ops agent can tune them without code changes. The texts below are the starting version. Keep them close to it.

## Facts object (built by `facts.py`)

Within a batch, items are identified by opaque ids (`m1`…`m10`). **Never include** phone, email, last name, client_key, notes, or anything about no-shows or cancellations.

```json
{
  "id": "m1",
  "touch": 1,
  "channels": ["sms", "email"],
  "cycle_type": "rebook",
  "variant": "recent",
  "client": { "first_name": "Kiara", "visits_12m": 3, "is_regular": true },
  "last_visit": { "service": "Traditional Sew-In", "family_label": "sew-in", "date_text": "Oct 28", "weeks_ago": 5, "months_ago": 1 },
  "recommend": {
    "service": "Sew-In Maintenance",
    "price_text": "$300",
    "is_their_usual": false,
    "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh",
    "about": "<Acuity description of the recommended service, first 300 characters, or null>"
  },
  "offer": null,
  "featured": null,
  "openings": { "text": "openings this Thursday and Saturday" },
  "occasion": null,
  "previous_touch": null
}
```

Field rules:

| Field | How it's built |
|---|---|
| `client.first_name` | Cleaned: first token, letters plus `'` and `-`, 2–20 characters, title-cased. NULL if it looks like a test name, initials, or all consonants. `is_regular` = `visits_12m >= 3`. |
| `last_visit.date_text` | e.g. `"Oct 28"`. `weeks_ago` is rounded; `months_ago` = floor(days / 30). Use weeks under 10 weeks, months after (the AI chooses by the rule below). |
| `recommend.price_text` | From the catalog price, live: `"$300"` (no cents when the cents are zero). |
| `recommend.is_their_usual` | True when the recommended type equals a type they had in the last 12 months. |
| `offer` | `{"kind": "weekly"\|"winback", "text": "$25 off your next service", "code": "WELCOME25" \| null, "terms": "one use per client" \| null}`, only if valid ([04](04-integrations.md) code check). |
| `featured` | `{"angle": "Holiday glam: be party-ready"}` when the cycle uses the weekly focus. |
| `openings` | Only when Acuity `availability/dates` shows free dates in the next 7 days for the recommended type. Text: weekdays of the first two dates, `"openings this Thursday and Saturday"`, or `"openings next week"`. Otherwise NULL, and then **no** urgency or availability wording is allowed. |
| `occasion` | From `config/seasons.yaml`: the next occasion within 21 days (Christmas Dec 25, New Year's Eve, Valentine's Day, Mother's Day, prom season Apr 15–May 31, back to school Aug 1–31, Thanksgiving, Halloween), as `{"name", "date_text"}`. Otherwise NULL. |
| `previous_touch` | For touch 2: `{"sms": "<touch-1 SMS as sent>", "sent_text": "Dec 3"}`. |

## Writer prompt (`writer.md`)

```text
You write short, personal marketing messages for Hair Queen LA, a hair salon and hair store in Hollywood,
Los Angeles. Each message goes to ONE past salon client to invite them to book again.

You get a JSON list of items. Each item has facts about one client. Write, for each item:
- "sms" if "sms" is in channels (else null)
- "email_subject" and "email_body" if "email" is in channels (else null)

VOICE: warm, friendly, natural, like a front-desk person who knows the client. Simple words. Confident, never pushy.
No hype, no guilt ("we miss you", "it's been too long", "where have you been"), no ALL CAPS words, at most one "!".

FACTS: use ONLY the facts given. Do not invent anything: no discounts, codes, deadlines, stylists, product
claims, results, availability, or reasons. You may use recommend.why and recommend.about if they help.
- Name: use client.first_name exactly ("Hi Kiara!"). If it is null, start with "Hi!" (SMS) or "Hi there," (email).
- Mention what they had (last_visit.service or last_visit.family_label) and roughly how long ago
  (weeks if under 10 weeks, else months; "about 5 weeks", "a few months").
- Recommend exactly ONE service: recommend.service with recommend.price_text, written exactly as given.
  If recommend.is_their_usual is false, present it as a suggestion, not "your usual".
- Put the literal token [BOOKING_LINK] where the booking link goes (code replaces it). No other links.
- offer: only if not null. Use offer.text and offer.code exactly; add offer.terms if not null. If offer is null,
  never mention discounts, deals, codes, "free", "save", or "promo".
- featured: if not null, you may use featured.angle as the theme.
- openings: only if not null, you may say openings.text. Otherwise do not mention availability or urgency.
- occasion: only if not null, you may mention it naturally (e.g. ready for Christmas).
- Never mention: stylist names, no-shows, cancellations, prices of past visits, "AI", "automated", other services.
- cycle_type "winback": they have not been in for months. Welcome them back warmly; lead with the offer if any.
- touch 2: a short, friendly follow-up to previous_touch. Do NOT repeat its wording; one or two sentences.

SMS FORMAT: start with "Hair Queen LA: ", end with " Reply STOP to end". Plain text, no emoji, straight quotes.
Max 280 characters counting [BOOKING_LINK] as 50 characters. Touch 2 max 200.

EMAIL FORMAT: subject 20-60 characters, no emoji, no "Re:". Body 50-120 words, 2-3 short paragraphs separated
by a blank line, starts with "Hi <name>," or "Hi there,", contains [BOOKING_LINK] once (twice at most).
No sign-off: the email template adds "Hair Queen LA" and the unsubscribe line. No "Reply STOP" in email.

VARIETY: make each item's wording different from the others in this list.

Return ONLY JSON matching the schema: {"items":[{"id","sms","email_subject","email_body"}]}.

ITEMS:
<facts JSON array>
```

## Reviewer prompt (`reviewer.md`)

```text
You check marketing messages written for Hair Queen LA salon clients. For each item you get the FACTS and the
DRAFT. Be strict about accuracy and relevance, relaxed about style.
Return verdict "fix" with short, specific problems if ANY of these is true, else "pass":
1. It states anything not supported by the facts (a discount, deadline, availability, stylist, result,
   product claim, a reason not in recommend.why/about, a different price or service).
2. The name is wrong, or a name is used when first_name is null.
3. It calls the recommended service "your usual" or similar while recommend.is_their_usual is false.
4. It does not fit the client's history (e.g. recommends something unrelated without saying it is a suggestion).
5. Tone is pushy, guilt-tripping, over-excited, or sounds like spam; or the English is awkward or unnatural.
6. Touch 2 repeats touch 1 instead of a short follow-up.
7. The SMS and the email contradict each other.
Scores 1-5: accuracy, relevance, tone. Return ONLY JSON matching the schema.
<items: [{"id", "facts", "draft": {"sms","email_subject","email_body"}}]>
```

## Rewrite prompt (`rewrite.md`)

The writer prompt, plus, for each failing item, `previous_draft` and `problems` (from the validator and the reviewer): "Fix every problem. Keep what was fine. Same format and rules." Only the failing items are sent.

## JSON schemas

These are files in `ai/schemas/`. Codex `--output-schema` wants strict schemas: `additionalProperties: false`, and every property required, using `["string", "null"]` for optional values.

```json
// writer_output.json
{"type":"object","additionalProperties":false,"required":["items"],
 "properties":{"items":{"type":"array","items":{"type":"object","additionalProperties":false,
   "required":["id","sms","email_subject","email_body"],
   "properties":{"id":{"type":"string"},"sms":{"type":["string","null"]},
                 "email_subject":{"type":["string","null"]},"email_body":{"type":["string","null"]}}}}}}
// reviewer_output.json
{"type":"object","additionalProperties":false,"required":["items"],
 "properties":{"items":{"type":"array","items":{"type":"object","additionalProperties":false,
   "required":["id","verdict","problems","accuracy","relevance","tone"],
   "properties":{"id":{"type":"string"},"verdict":{"enum":["pass","fix"]},
                 "problems":{"type":"array","items":{"type":"string"}},
                 "accuracy":{"type":"integer","minimum":1,"maximum":5},
                 "relevance":{"type":"integer","minimum":1,"maximum":5},
                 "tone":{"type":"integer","minimum":1,"maximum":5}}}}}}
```

**The output must contain exactly the batch's ids.** A missing id counts as a failed item; an extra id is ignored. The reviewer must also give `accuracy ≥ 4`; otherwise the draft is treated as "fix".

## Normalize (code, before validation)

1. Curly quotes `‘’“”` become `'` and `"`; dashes `–—` become `-`; `…` becomes `...`; non-breaking spaces become spaces.
2. Emoji are removed from the SMS. Repeated spaces collapse to one, and the text is trimmed.
3. `[BOOKING_LINK]` is replaced by the real link, **after** the placeholder count check.
4. The email HTML is built from the text: escape the text, blank line → `<p>`, newline → `<br>`, the link becomes `<a href>`.

## Deterministic validation

The validator lives in `validate.py`. Each failed check returns a problem string in plain English ("SMS mentions $25 but no offer was given"). Test each check with passing and failing examples.

**SMS checks:**

| # | Check |
|---|---|
| S1 | Starts with `Hair Queen LA: ` and ends with `Reply STOP to end` |
| S2 | `[BOOKING_LINK]` appears exactly once before substitution. No other URL, `www.` or domain (`\.(com\|net\|org\|me\|co\|online)\b`) |
| S3 | After substitution: at most 306 characters, every character in the GSM-7 basic set plus extensions (else it would be sent as UCS-2). Touch 2: at most 230 |
| S4 | Name: `first_name` given → it's the only capitalized word right after a greeting. `first_name` null → no greeting with a name other than "there" |

**Checks on every text** (SMS, email subject and email body):

| # | Check |
|---|---|
| A1 | **Money and percentages:** every `$<n>` and `<n>%` is either `recommend.price_text` or appears in `offer.text`/`offer.terms` |
| A2 | **Offer words:** with `offer` null, none of `discount, promo, coupon, code, deal, save, savings, free, % off, $… off` (case-insensitive, whole words). With an offer: the code token, if any, equals `offer.code`. No other token that looks like a code (`\b[A-Z]{3,}\d+\b`) |
| A3 | **Services:** `recommend.service` appears (case-insensitive). No other catalog display name or family label appears, except `last_visit.service`, `last_visit.family_label` and the featured service. Match the longest name first, so "Wig Install & Makeup Combo" doesn't also count as "Wig Install" |
| A4 | **Dates and urgency:** weekday or month-day mentions only if they appear in `openings.text`, `occasion` or `last_visit.date_text`. With `openings` null, none of `this week, today, tomorrow, spots, slots, openings, availability, last chance, hurry, limited, ends soon, only a few` |
| A5 | **Banned:**<br>• stylist names (setting `STYLIST_NAMES`; default `Nicole, Tristan, Tristian, Mia, Jade, Erica, Bree, Kai, Michael`, matched as whole words);<br>• `miss you`, `too long`, `where have you been`;<br>• `guarantee`, `#1`, `best in`, `damage-free`, `hair growth`;<br>• `no-show`, `cancel`, `AI`, `automated`;<br>• ALL CAPS words longer than 3 letters other than `STOP` and `offer.code`;<br>• more than one `!` in the SMS, or more than two in the email |

**Email checks:**

| # | Check |
|---|---|
| E1 | Subject is 15–60 characters, has no emoji, and doesn't start with `Re:` or `Fwd:` |
| E2 | Body is 40–140 words and starts with `Hi <first_name>,` or `Hi there,`. `[BOOKING_LINK]` appears 1–2 times; no other URLs |
| E3 | No sign-off: the last paragraph doesn't match `^(best|love|xo|thanks|thank you|cheers|warmly|sincerely)\b` or "Hair Queen LA team". No `Reply STOP` |

**Touch 2 and batch checks:**

| # | Check |
|---|---|
| T2 | The SMS's word-level similarity to `previous_touch.sms` is at most 0.6 (Jaccard on lower-case words) |
| B1 | **Batch variety** (warning only, not a failure): two SMS in a batch with Jaccard above 0.85 are flagged in `validation.warnings` |

## Examples

These are examples for the prompts' style, **not** templates. Don't copy them verbatim into the prompt; include at most two as "style examples".

**Rebook, sew-in, 5 weeks, Sew-In Maintenance $300, openings known.**

> **SMS:** Hair Queen LA: Hi Kiara! It's been about 5 weeks since your sew-in, a good time for a Sew-In Maintenance ($300) to keep it neat. We have openings this Thursday and Saturday: [BOOKING_LINK] Reply STOP to end
>
> **Email subject:** Time to refresh your sew-in, Kiara
>
> **Email body:**
> Hi Kiara,
>
> It's been about 5 weeks since your Traditional Sew-In with us. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
>
> Our Sew-In Maintenance is $300, and we have openings this Thursday and Saturday. You can book here: [BOOKING_LINK]
>
> We'd love to see you again soon.

**Rebook, touch 2, six days later.**

> **SMS:** Hair Queen LA: Hi Kiara, just a quick follow-up: your Sew-In Maintenance ($300) is easy to book here: [BOOKING_LINK] Reply STOP to end

**Win-back, 7 months, last service Wig Install, offer "$25 off your next service" with code WELCOME25.**

> **SMS:** Hair Queen LA: Hi Raven! It's been a few months since your wig install with us. Come back for a fresh Wig Install ($300) and take $25 off your next service with code WELCOME25: [BOOKING_LINK] Reply STOP to end
>
> **Email subject:** Welcome back, Raven: $25 off your next visit

**Featured, silk-press client, feature = Genie Ponytail ($200), angle "Holiday glam", occasion Christmas, no offer.**

> **SMS:** Hair Queen LA: Hi Nia! Getting ready for Christmas? Our Genie Ponytail ($200) is a sleek look for holiday parties. Book here: [BOOKING_LINK] Reply STOP to end

**Not allowed (each one fails a check):**

| Draft fragment | Fails because |
|---|---|
| "Only 2 spots left this week!" | No openings fact (A4) |
| "Nicole would love to see you" | Stylist name (A5) |
| "Your usual Sew-In Maintenance" | `is_their_usual` is false (reviewer) |
| "Get 10% off" | No offer (A1, A2) |
| "Book now before prices go up" | Invented claim (reviewer) |

## Batching and AI budget (ChatGPT Plus)

- Up to `AI_BATCH_SIZE` (10) items per call, one call at a time.
- Per batch: 1 writer call + 1 reviewer call, plus at most 1 rewrite call for the failing items, and 1 more review of those.
- At about 40 new cycles and about 25 touch-2 messages a day, that's around 7 batches, so **about 15–25 CLI calls a day**, well inside Plus limits. Touch-2 batches skip the reviewer when `AI_REVIEW_TOUCH2=no` (default `yes`).
- If the Codex usage limit is hit, the runner switches to Gemini ([02](02-architecture.md#ai-runner-codex-primary-google-fallback)). If both are down, messages wait (`waiting_ai`) and are retried at the next plan run. **Nothing unwritten is ever sent.**
- There is **no fixed-template fallback** in v1. The owner may approve fixed templates later (setting `TEMPLATE_FALLBACK=no`).
