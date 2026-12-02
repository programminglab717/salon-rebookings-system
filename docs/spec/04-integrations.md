# 04 · Integrations

Write one thin client per service in `clients/`, plus fakes in `clients/fakes.py` with the same interface.

**General rules for every client:**
- **Timeouts:** 20 s connect + read.
- **Reads:** retry 3 times with backoff on 429, 5xx and network errors.
- **Sends (GHL SMS, ReachInbox add-lead):** never retry. A timeout is recorded as `failed` with `error='timeout (may have been sent)'` and **is not retried automatically**; the dashboard shows it.
- **User-Agent:** send `hq-growth/1.0` on every request. ReachInbox's Cloudflare blocks Python's default agent (error 1010).
- **Errors:** raise a typed `ApiError(service, status, body_excerpt)`. Never put tokens in an exception message.
- **Fakes:** in `SEND_MODE=shadow`, the **send** methods are replaced by fakes, and their calls are recorded in `messages.decision`. **Reads stay real** (in production), so shadow mode exercises the real policy checks.

The ops agent verified these calls on the live accounts between 2026-11-19 and 2026-12-02, except where marked *verify*.

---

## Acuity Scheduling (read only)

- **Base:** `https://acuityscheduling.com/api/v1`. **Auth:** HTTP Basic, user = Acuity **user ID**, password = **API key** (env `ACUITY_USER_ID`, `ACUITY_API_KEY`).
- **Rate:** keep to 2 requests per second or less. A full 400-day sync is 2–3 calls.

| Call | Use |
|---|---|
| `GET /appointment-types` | Catalog. Fields: `id, name, active, private, price` (string, e.g. `"300.00"`), `duration` (min), `category` (may have a leading space: trim it), `description`, `schedulingUrl`. See `fixtures/acuity_appointment_types.json` (50 types). |
| `GET /appointments?minDate=YYYY-MM-DD&maxDate=YYYY-MM-DD&max=5000&showall=true&excludeForms=true` | Every appointment in the range, **cancelled ones included** (`showall=true`, verified). Split into ≤ 200-day ranges. |
| `GET /appointments?email=<email>&minDate=<today>&showall=false&max=20` | Just-in-time "has a future booking?" check at send time. There is also a `phone` filter: *verify* it matches regardless of format. Otherwise use the email filter, plus the synced visits (synced within the last hour) for phone-only clients. |
| `GET /availability/dates?month=YYYY-MM&appointmentTypeID=<id>&timezone=America/Los_Angeles` | `[{date}]`: days with free slots. Used for the "openings" fact. **Cache it per type per run.** |
| `GET /availability/times?date=YYYY-MM-DD&appointmentTypeID=<id>&timezone=America/Los_Angeles` | Optional: `[{time, slotsAvailable}]`. Not needed in v1. |

**Appointment fields:**
- Identity and timing: `id, firstName, lastName, phone, email, datetime, datetimeCreated`.
  - `datetime` is like `"2026-11-14T10:00:00-0800"`; `datetimeCreated` is the booking time and is used for attribution.
- Service and price: `type, appointmentTypeID, price, priceSold, addonIDs, calendar`.
  - `type` is the full name with add-ons, e.g. `"Traditional Sew In + Take Down "`. `appointmentTypeID` is the base service.
- Status and labels: `canceled, labels[{id,name,color}]`.
- **There is no `noShow` field** in this account's responses. No-shows are the label `"No Show"`. Other labels: `Checked In`, `Confirmed`, `Completed`, `Cancelled`, `MODEL`.
- Phone formats vary (`(323) 555-0101`, `3235550101`, `+13235550101`). Some appointments have no phone or no email.
- The real data covers Dec 2025 onwards. Older history isn't needed (365-day limit).
- **Booking link** for a service: `https://HairQueenLA.as.me/?appointmentType=<id>`, the same as `schedulingUrl`. Use the catalog's `link`, never build URLs in prompts.
- **Private types** (all color services) can't be recommended: `bookable = active AND NOT private AND family IS NOT NULL`.

---

## GoHighLevel (LeadConnector API v2): SMS + contact checks

- **Base:** `https://services.leadconnectorhq.com`. **Auth:** `Authorization: Bearer <Private Integration Token>` (env `GHL_TOKEN`). **Location:** env `GHL_LOCATION_ID`.
- **Version header** (required): `Version: 2021-07-28` for `/contacts…`, `Version: 2021-04-15` for `/conversations…`.
- **Rate:** 100 requests per 10 s per location, plus a daily cap. One client uses about 4 reads and 3 writes.

| Call | Body / query | Response used |
|---|---|---|
| `GET /contacts/search/duplicate?locationId=&number=<E.164>` (read) | Also `&email=` for email-only clients | `{contact: {...} \| null}`: `id, firstName, dnd, dndSettings: {SMS:{status}, Email:{status}, ...}`. Status values: `active`, `inactive`, `permanent` |
| `GET /conversations/search?locationId=&contactId=&limit=5` (read) | | `{conversations: [{id, lastMessageDate}]}`. Use the newest |
| `GET /conversations/<id>/messages?limit=50` (read) | | `{messages: {messages: [{direction: 'outbound'\|'inbound', messageType: 'TYPE_SMS'\|'TYPE_EMAIL'\|'TYPE_INSTAGRAM'\|..., dateAdded}]}}`. **The sort order isn't documented**: sort by `dateAdded` yourself. Ignore outbound `messageType` values matching `ACTIVITY`, `NO_SHOW` or `CALL` |
| `POST /contacts/upsert` (write, live only) | `{locationId, phone, source: 'Acuity (salon rebooking)'}`. Send **only the phone** (plus `firstName` only if the contact is new: do a duplicate search first), so existing contacts are never changed | `{contact: {id, dnd, dndSettings}, new}` |
| `POST /conversations/messages` (**send, no retry**) | `{type: 'SMS', contactId, message}` | `{conversationId, messageId}` |
| `POST /contacts/<id>/tags` | `{tags: ['salon-rebooking']}` (setting `GHL_TAG`). Adds; never removes | |

- **DND check:** `dnd === true` **or** `dndSettings.SMS.status` is `active` or `permanent` → the client is SMS opted out (permanent for this flow). The same applies to `dndSettings.Email` for email.
- **Re-check DND on the upserted contact right before sending.** It can differ from the search result.
- **GHL can't be read** (error or timeout on any read): **postpone 1 day**. Never treat it as "no messages".

---

## ReachInbox: email

- **Base:** `https://api.reachinbox.ai/api/v1`. **Auth:** `Authorization: Bearer <key>` (env `REACHINBOX_API_KEY`). **Campaign:** setting `REACHINBOX_CAMPAIGN_ID`.
  - The owner will duplicate the wig-maintenance campaign 163466 into **"HQ Salon Rebooking"**. Its email template is `{{subject}}` / `{{body}}` and adds the sign-off and unsubscribe line itself.
- **Rate:** 5 requests per second. **User-Agent is required** (Cloudflare 1010 otherwise).

To send one email, always use these steps in order (verified live 2026-11-25):

1. `GET /leads/details?campaignId=<id>&email=<email>` returns **404** if the lead isn't in the campaign, else `{data: {id, ...}}`. Read the id defensively.
2. If found: `POST /leads/action` with `{campaignId: <number>, action: 'delete', includeLeadIds: [<id>]}`, then **wait 5 s**.
3. `POST /leads/add` (**send, no retry**) with `{campaignId: <number>, leads: [{email, firstName, subject, body}], newCoreVariables: ['subject', 'body']}`.
   - `body` is HTML. Escape `& < > "`; a blank line becomes `<p>`; a single newline becomes `<br>`; URLs become `<a href>`.
   - The response is "Leads are being added…" with no lead id. ReachInbox sends within minutes, from its rotating sender inboxes.

- **Email replies** to this campaign reach the existing n8n email reply agent (its webhook covers every campaign). Nothing to build here.
- An email failure never blocks the SMS. It is recorded as `email_sent=false` with the error.

---

## Shopify Admin GraphQL: consent and offer codes (read only)

- **Token:** `POST https://<SHOPIFY_STORE_DOMAIN>/admin/oauth/access_token` with JSON `{client_id, client_secret, grant_type: 'client_credentials'}` returns `{access_token, expires_in: 86399}`.
  - Cache it in memory until 1 h before expiry.
  - Env: `SHOPIFY_STORE_DOMAIN`, `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET`.
  - The app has the scopes `read_customers`, `read_orders`, `read_discounts` (and others).
- **Endpoint:** `POST https://<domain>/admin/api/2026-10/graphql.json` with header `X-Shopify-Access-Token`.

**Consent by phone.** This is the query the live maintenance flow uses; copy it exactly:

```graphql
query($q: String!) { customers(first: 1, query: $q) { nodes { id firstName
  defaultPhoneNumber { smsMarketingConsent { state } } defaultEmailAddress { marketingState } } } }
# variables: { "q": "phone:+13235550101" }   (or "email:x@y.com" for email-only clients)
```

- `smsMarketingConsent.state == 'UNSUBSCRIBED'` → SMS opted out.
- `defaultEmailAddress.marketingState == 'UNSUBSCRIBED'` → email opted out.
- No customer found = unknown, which is **allowed** (owner decision D2).
- Re-check every 14 days per client (`consent_checked_at`), and always within 24 h before touch 1.

**Offer code check** (weekly offer and win-back offer), at plan time:

```graphql
query($c: String!) { codeDiscountNodeByCode(code: $c) { id codeDiscount {
  ... on DiscountCodeBasic { title status startsAt endsAt }
  ... on DiscountCodeBxgy { title status startsAt endsAt }
  ... on DiscountCodeFreeShipping { title status startsAt endsAt } } } }
```

*Verify* this against the 2026-10 schema; `codeDiscountNodeByCode` has existed for several versions.

- The code is usable only if it exists, `status == 'ACTIVE'`, and `endsAt` is null or after the planned send day + 7 days.
- If it isn't usable, the cycle is planned **without** the offer (not cancelled), and a warning `ops.events` row is written once per day: "Win-back offer code X is not active in Shopify".

---

## Our database (other flows' state)

See [03](03-database.md#tables-this-service-reads-owned-by-others-never-write-to-them-except-where-noted). All queries are in `core/policy.py`, with parameters. The SQL the maintenance flow uses for the same checks is reproduced in [05](05-contact-policy.md#reference-sql), so behaviour matches.
