# 06 · Service rules (what to recommend, and when)

The source of truth is [config/service_rules.yaml](config/service_rules.yaml). The ops agent checked it against all 50 Acuity types: every type is in exactly one family, and every stage service is active and public. `catalog.py` loads it, and `segment.py` applies it. **Add a test that fails if a new Acuity type isn't mapped to a family**: it should log a warning event, not crash.

## Concepts

- **Family:** a group of services that behave alike (sew-in, tape-ins, silk press…). Each visit gets the family of its `appointmentTypeID`.
  - Retired types that no longer exist in Acuity are matched by name with `retired_type_patterns`.
  - Unknown types get family `NULL`. They are never recommended, and a visit of an unknown type doesn't make a client due.
- **Last family:** the family of the client's **last completed visit**. If that visit is a `take_down` and the client also had an install in the same family within 3 days before or after, use the install's family.
- **Stage:** a window of days since the last completed visit. Inside the window, the client is **due** for the stage's service:
  - `days < first stage.from_day`: not due yet.
  - `from_day ≤ days ≤ to_day`: due.
  - Variant A ends at 90 days; after that it's variant B.
- **Stage service resolution:**

  | `service` value | Resolves to |
  |---|---|
  | an id | that appointment type |
  | `same` | the type id of the last visit (the base `appointmentTypeID`, add-ons ignored) |
  | `last_in_family:<family>\|<fallback id>` | the most recent visit's type in that family, else the fallback |
  | `next_install` | `take_down.next_install[<last type id>]` |

  The resolved service must be **bookable** (active, public, in the catalog). Otherwise the client is not due, and a `ops.events` warning is written once per day per type.
- **`owned_by: maintenance`** (the wig family): variant A never creates a `rebook` cycle for it. Wig clients can still get `winback` and `featured` cycles when the contact policy allows, which mainly means P4 (not active in the maintenance flow).
- **`why`:** the only explanation of the timing the AI may use. It's optional in the message.
- **`confirmed`:** whether the owner has approved the timing. In `live` mode, unconfirmed stages are skipped unless `ALLOW_UNCONFIRMED_STAGES=yes`.

## Variant B (win-back) service choice

1. If this week's featured service is relevant to the client (`featured_audience` of its family intersects the client's `families_12m`) **and** the week's `audience` is `all` or `winback`: recommend the featured service.
2. Otherwise: the last family's `main_service`, resolved as above.
3. If that is `null` or not bookable (e.g. color, special): use `WINBACK_FALLBACK_SERVICE` (setting; default `73797595`, Wig Install). The facts then mark the service as a "suggestion", not "your usual", and the AI must word it that way.

## Featured cycles

- The week is the Monday-starting LA week containing `planned_for`. Its `growth.weekly_focus` row must be `active`, and its service bookable.
- The client is relevant if `featured_audience[focus family]` contains `*` or intersects `families_12m`.
- If the featured service **equals** a variant-A client's due stage service, create a `rebook` cycle instead, with `offer_kind='weekly'` when the week has an offer.
- With no active weekly focus, no featured cycles are planned. That's normal; it isn't an error.

## Proposed timings (owner to confirm; also in [11](11-open-items.md))

| Family (last service) | Recommend | From day | To day | Why (shown to the AI) |
|---|---|---|---|---|
| Wig install / glueless / combos / wig maintenance | owned by the maintenance flow | | | |
| Sew-in (traditional, closure, frontal, half-up) | Sew-In Maintenance ($300) | 21 | 41 | maintenance a few weeks in keeps it neat |
| | same sew-in again | 42 | 90 | most sew-ins are redone after 6–8 weeks |
| Sew-in maintenance | their last sew-in type | 21 | 90 | next step is a fresh install |
| Quick weave | Quick Weave | 28 | 90 | usually redone after ~4 weeks |
| Tape-ins | Clip-In / Tape-In Maintenance ($275) | 42 | 90 | moved up every 6–8 weeks |
| K-tips / I-tips | K-Tip / I-Tip Maintenance ($300) | 56 | 90 | maintenance after 8–12 weeks |
| Microlinks / hybrid / Brazilian knots | same service | 42 | 90 | **owner: which maintenance service?** |
| Ponytails | same ponytail | 21 | 90 | |
| Silk press | Silk Press | 21 | 90 | |
| Wash and style | Wash and Style | 14 | 90 | |
| Wash and braid down | Wash and Braid Down | 21 | 90 | |
| Natural haircut | Natural Haircut | 56 | 90 | |
| Miracle Knots | Miracle Knots | 42 | 90 | |
| Take-down only | the matching install | 7 | 90 | |
| Makeup, clip-ins, color, Bestie Deal | none (featured / win-back only) | | | |
