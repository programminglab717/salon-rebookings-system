# hq-growth dry run: salon rebooking

- **Now:** 2026-12-02T18:00:00+00:00 (LA: Wed Dec 02 10:00)
- **Mode:** shadow (nothing is sent). **AI:** fake. **Touch 1 planned for:** Wed Dec 02 10:30 LA
- **Data:** 481 appointments of 297 clients (anonymised fixtures).
- **Simulated (no DB):** no previous cycles; no GHL history, DND or Shopify opt-outs; 18 wig clients with a wig visit in the last 60 days are treated as active in the wig-maintenance flow (P4).
- **Featured week (simulated):** Genie Ponytail ($200), angle "Holiday glam: be party-ready", no weekly offer.
- **Unmapped Acuity types:** none

## Counts

### Clients per variant (days since last completed visit)

| Variant | Clients |
|---|---|
| winback | 157 |
| none (no completed visit in 0-365 days) | 74 |
| recent | 66 |

### Variant A: due by family and stage

| Family:stage / reason | Clients |
|---|---|
| not due - wig family belongs to the maintenance flow | 26 |
| not due - not due yet | 11 |
| sew_in:maintenance | 8 |
| sew_in:new_install | 7 |
| sew_in_maintenance:new_install | 5 |
| ponytail:redo | 3 |
| not due - no rebook timing for this service | 2 |
| tape_ins:move_up | 1 |
| silk_press:redo | 1 |
| microlinks:refresh | 1 |
| quick_weave:redo | 1 |

### Not picked (flow rules, before the contact policy)

| Reason | Clients |
|---|---|
| no completed visit in 0-365 days | 66 |
| not due: not due yet | 10 |
| excluded (staff / test / model) | 5 |
| has a booking | 5 |
| not due: no rebook timing for this service | 1 |

### Candidates by cycle type (priority: rebook, win-back, featured)

| Cycle type | Clients |
|---|---|
| winback | 156 |
| featured | 28 |
| rebook | 26 |

### Contact policy at plan time (every candidate)

| Rule: result | Clients |
|---|---|
| OK: Allowed: SMS + email | 154 |
| OK: Allowed: SMS | 30 |
| P4: In wig maintenance reminders | 18 |
| OK: Allowed: email | 8 |

### New cycles today: **40** (cap 40)

| Cycle type | Clients |
|---|---|
| rebook | 26 |
| winback | 14 |

### Excluded clients (staff / test / model)

| Reason | Clients |
|---|---|
| model | 5 |

## AI

- Calls: 8 (ok 8, failed 0); rewrite calls: 0
- Draft outcomes: {"ready": 40}
- Passed first time: 40; needed a rewrite: 0

## Sample messages (first 30 of 40)

### 1. Sasha - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in_maintenance:new_install; last visit Sew-In Maintenance on Sep 14 (79 days ago); visits in 12 months: 2
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "after a maintenance visit, the next step is usually a fresh install", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (189 chars): Hair Queen LA: Hi Sasha! It's been about 2 months since your sew-in maintenance. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in maintenance, Sasha
>
> Hi Sasha,
> 
> It's been about 2 months since your Sew-In Maintenance with us on Sep 14. After a maintenance visit, the next step is usually a fresh install.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We look forward to seeing you.

### 2. Maria - rebook (recent), Swoop Ponytails $200
- **Why picked:** due: ponytail:redo; last visit Swoop Ponytails on Sep 17 (76 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Swoop Ponytails", "price_text": "$200", "is_their_usual": true, "why": "many clients rebook their ponytail every few weeks", "about": "1-2 bundles will be needed for this style."}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Maria! It's been about 2 months since your ponytail. Book a Swoop Ponytails ($200) here: https://HairQueenLA.as.me/?appointmentType=74055984 Reply STOP to end

> **Email subject:** Time to refresh your ponytail, Maria
>
> Hi Maria,
> 
> It's been about 2 months since your Swoop Ponytails with us on Sep 17. Many clients rebook their ponytail every few weeks.
> 
> Our Swoop Ponytails is $200. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74055984
> 
> Whenever you are ready, our team is happy to help you choose the look that fits you best. We'd love to see you again soon.

### 3. Gabrielle - rebook (recent), Braided Ponytail $200
- **Why picked:** due: ponytail:redo; last visit Braided Ponytail on Sep 25 (68 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS; channels: sms
- **Facts:** `{"recommend": {"service": "Braided Ponytail", "price_text": "$200", "is_their_usual": true, "why": "many clients rebook their ponytail every few weeks", "about": "Wash and braiding hair included for natural hair Colors.\n* Please contact in advance for special colors."}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (181 chars): Hair Queen LA: Hi Gabrielle! It's been about 2 months since your ponytail. Book a Braided Ponytail ($200) here: https://HairQueenLA.as.me/?appointmentType=74055331 Reply STOP to end

### 4. Gabrielle - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in_maintenance:new_install; last visit Sew-In Maintenance on Sep 26 (67 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": false, "why": "after a maintenance visit, the next step is usually a fresh install", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (193 chars): Hair Queen LA: Hi Gabrielle! It's been about 2 months since your sew-in maintenance. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in maintenance, Gabrielle
>
> Hi Gabrielle,
> 
> It's been about 2 months since your Sew-In Maintenance with us on Sep 26. After a maintenance visit, the next step is usually a fresh install.
> 
> Our Traditional Sew-In is $350, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We look forward to seeing you.

### 5. Yasmin - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Sep 6 (87 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (178 chars): Hair Queen LA: Hi Yasmin! It's been about 2 months since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Yasmin
>
> Hi Yasmin,
> 
> It's been about 2 months since your Traditional Sew-In with us on Sep 6. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We'd love to see you again soon.

### 6. Layla - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Sep 8 (85 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (177 chars): Hair Queen LA: Hi Layla! It's been about 2 months since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Layla
>
> Hi Layla,
> 
> It's been about 2 months since your Traditional Sew-In with us on Sep 8. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We'd love to see you again soon.

### 7. Essence - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Sep 17 (76 days ago); visits in 12 months: 3
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (179 chars): Hair Queen LA: Hi Essence! It's been about 2 months since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Essence
>
> Hi Essence,
> 
> It's been about 2 months since your Traditional Sew-In with us on Sep 17. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> Whenever you are ready, our team is happy to help you choose the look that fits you best. We look forward to seeing you.

### 8. Valerie - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Closure Sew-In on Oct 22 (41 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (178 chars): Hair Queen LA: Hi Valerie! It's been about 6 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Valerie
>
> Hi Valerie,
> 
> It's been about 6 weeks since your Closure Sew-In with us on Oct 22. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> It would be great to have you back in the chair.

### 9. Precious - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Oct 1 (62 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (179 chars): Hair Queen LA: Hi Precious! It's been about 9 weeks since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Precious
>
> Hi Precious,
> 
> It's been about 9 weeks since your Traditional Sew-In with us on Oct 1. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We'd love to see you again soon.

### 10. Raven - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Oct 1 (62 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Raven! It's been about 9 weeks since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Raven
>
> Hi Raven,
> 
> It's been about 9 weeks since your Traditional Sew-In with us on Oct 1. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We'd love to see you again soon.

### 11. Cierra - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Oct 3 (60 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (177 chars): Hair Queen LA: Hi Cierra! It's been about 9 weeks since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Cierra
>
> Hi Cierra,
> 
> It's been about 9 weeks since your Traditional Sew-In with us on Oct 3. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> Whenever you are ready, our team is happy to help you choose the look that fits you best. We look forward to seeing you.

### 12. Jasmine - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Oct 24 (39 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (178 chars): Hair Queen LA: Hi Jasmine! It's been about 6 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Jasmine
>
> Hi Jasmine,
> 
> It's been about 6 weeks since your Traditional Sew-In with us on Oct 24. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> We'd love to see you again soon.

### 13. Nia - rebook (recent), Silk Press $200
- **Why picked:** due: silk_press:redo; last visit Silk Press on Oct 25 (38 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Silk Press", "price_text": "$200", "is_their_usual": true, "why": "a silk press is usually refreshed every 2 to 4 weeks", "about": "Achieve sleek, shiny, and smooth hair with our silk press service. This heat based techniques straightens your natural texture without harsh chemicals, leaving your hair softs, bouncy, and frizz free. Ideal for a polished look that lasts, our expert stylist will ensure your hair remains healthy and "}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (170 chars): Hair Queen LA: Hi Nia! It's been about 5 weeks since your silk press. Book a Silk Press ($200) here: https://HairQueenLA.as.me/?appointmentType=74054569 Reply STOP to end

> **Email subject:** Time to refresh your silk press, Nia
>
> Hi Nia,
> 
> It's been about 5 weeks since your Silk Press with us on Oct 25. A silk press is usually refreshed every 2 to 4 weeks.
> 
> Our Silk Press is $200. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054569
> 
> It would be great to have you back in the chair.

### 14. Jasmine - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in_maintenance:new_install; last visit Sew-In Maintenance on Oct 27 (36 days ago); visits in 12 months: 2
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": false, "why": "after a maintenance visit, the next step is usually a fresh install", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (190 chars): Hair Queen LA: Hi Jasmine! It's been about 5 weeks since your sew-in maintenance. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in maintenance, Jasmine
>
> Hi Jasmine,
> 
> It's been about 5 weeks since your Sew-In Maintenance with us on Oct 27. After a maintenance visit, the next step is usually a fresh install.
> 
> Our Traditional Sew-In is $350, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> We'd love to see you again soon.

### 15. Sasha - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Oct 28 (35 days ago); visits in 12 months: 11
- **Policy:** OK - Allowed: SMS; channels: sms
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": true, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Sasha! It's been about 5 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

### 16. Zaria - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Oct 28 (35 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS; channels: sms
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Zaria! It's been about 5 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

### 17. Precious - rebook (recent), Traditional Sew-In $350
- **Why picked:** due: sew_in:new_install; last visit Traditional Sew-In on Oct 9 (54 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": "most sew-ins are redone after about 6 to 8 weeks", "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (179 chars): Hair Queen LA: Hi Precious! It's been about 8 weeks since your sew-in. Book a Traditional Sew-In ($350) here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Precious
>
> Hi Precious,
> 
> It's been about 8 weeks since your Traditional Sew-In with us on Oct 9. Most sew-ins are redone after about 6 to 8 weeks.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> Whenever you are ready, our team is happy to help you choose the look that fits you best. We look forward to seeing you.

### 18. Raven - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Oct 30 (33 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88); B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Raven! It's been about 5 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Raven
>
> Hi Raven,
> 
> It's been about 5 weeks since your Traditional Sew-In with us on Oct 30. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> We look forward to seeing you.

### 19. Ashley - rebook (recent), Swoop Ponytails $200
- **Why picked:** due: ponytail:redo; last visit Swoop Ponytails on Oct 31 (32 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Swoop Ponytails", "price_text": "$200", "is_their_usual": true, "why": "many clients rebook their ponytail every few weeks", "about": "1-2 bundles will be needed for this style."}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Ashley! It's been about 5 weeks since your ponytail. Book a Swoop Ponytails ($200) here: https://HairQueenLA.as.me/?appointmentType=74055984 Reply STOP to end

> **Email subject:** Time to refresh your ponytail, Ashley
>
> Hi Ashley,
> 
> It's been about 5 weeks since your Swoop Ponytails with us on Oct 31. Many clients rebook their ponytail every few weeks.
> 
> Our Swoop Ponytails is $200. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74055984
> 
> It would be great to have you back in the chair.

### 20. Maria - rebook (recent), Quick Weave $250
- **Why picked:** due: quick_weave:redo; last visit Quick Weave on Oct 25 (38 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS; channels: sms
- **Facts:** `{"recommend": {"service": "Quick Weave", "price_text": "$250", "is_their_usual": true, "why": "a quick weave is usually redone after about 4 weeks", "about": "This service is where you bond hair extensions onto a protective cap that sits over your natural hair. Your natural hair is braided down or molded flat first, so it stays protected. Once tha cap is secure, we glue the extensions onto it to create your desired style- Whether that's long, short, curly"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (174 chars): Hair Queen LA: Hi Maria! It's been about 5 weeks since your quick weave. Book a Quick Weave ($250) here: https://HairQueenLA.as.me/?appointmentType=79843393 Reply STOP to end

### 21. Cierra - rebook (recent), Brazilian Knots $850
- **Why picked:** due: microlinks:refresh; last visit Brazilian Knots on Oct 14 (49 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: email; channels: email
- **Facts:** `{"recommend": {"service": "Brazilian Knots", "price_text": "$850", "is_their_usual": true, "why": "extensions usually need a refresh after about 6 to 8 weeks", "about": "Brazilian Knots are a luxurious strand-by-strand hair installation method that delivers maximum volume, movement, and a completely natural look—without the use of glue, heat, or braids. This technique uses an elastic thread to securely attach extensions to your natural hair, creating a seamless blen"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **Email subject:** Time to refresh your extensions, Cierra
>
> Hi Cierra,
> 
> It's been about 7 weeks since your Brazilian Knots with us on Oct 14. Extensions usually need a refresh after about 6 to 8 weeks.
> 
> Our Brazilian Knots is $850. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=84861200
> 
> It would be great to have you back in the chair.

### 22. Unique - rebook (recent), Clip-In / Tape-In Maintenance $275
- **Why picked:** due: tape_ins:move_up; last visit Tape Ins on Oct 14 (49 days ago); visits in 12 months: 3
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Clip-In / Tape-In Maintenance", "price_text": "$275", "is_their_usual": true, "why": "tape-ins are usually moved up every 6 to 8 weeks", "about": "This service will include a tightening and adjustment of hair extensions. You will also receive a wash and"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (190 chars): Hair Queen LA: Hi Unique! It's been about 7 weeks since your tape-ins. Book a Clip-In / Tape-In Maintenance ($275) here: https://HairQueenLA.as.me/?appointmentType=87792518 Reply STOP to end

> **Email subject:** Time to refresh your tape-ins, Unique
>
> Hi Unique,
> 
> It's been about 7 weeks since your Tape Ins with us on Oct 14. Tape-ins are usually moved up every 6 to 8 weeks.
> 
> Our Clip-In / Tape-In Maintenance is $275. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792518
> 
> It would be great to have you back in the chair.

### 23. Essence - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Nov 5 (27 days ago); visits in 12 months: 3
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (178 chars): Hair Queen LA: Hi Essence! It's been about 4 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Essence
>
> Hi Essence,
> 
> It's been about 4 weeks since your Traditional Sew-In with us on Nov 5. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> We look forward to seeing you.

### 24. Nia - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Closure Sew-In on Nov 7 (25 days ago); visits in 12 months: 2
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Warnings:** B1: very similar to another SMS in the batch (0.88)
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (174 chars): Hair Queen LA: Hi Nia! It's been about 4 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Nia
>
> Hi Nia,
> 
> It's been about 4 weeks since your Closure Sew-In with us on Nov 7. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> We'd love to see you again soon.

### 25. Raven - rebook (recent), Closure Sew-In $375
- **Why picked:** due: sew_in_maintenance:new_install; last visit Sew-In Maintenance on Nov 8 (24 days ago); visits in 12 months: 3
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Closure Sew-In", "price_text": "$375", "is_their_usual": true, "why": "after a maintenance visit, the next step is usually a fresh install", "about": "Includes a wash and blow dry before installation. A closure piece is used to create a natural scalp look without leaving natural hair out.\nBenefits\n• Protects natural hair completely\n• Natural scalp appearance\n• Long-lasting style"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (184 chars): Hair Queen LA: Hi Raven! It's been about 3 weeks since your sew-in maintenance. Book a Closure Sew-In ($375) here: https://HairQueenLA.as.me/?appointmentType=74056479 Reply STOP to end

> **Email subject:** Time to refresh your sew-in maintenance, Raven
>
> Hi Raven,
> 
> It's been about 3 weeks since your Sew-In Maintenance with us on Nov 8. After a maintenance visit, the next step is usually a fresh install.
> 
> Our Closure Sew-In is $375. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74056479
> 
> It would be great to have you back in the chair.

### 26. Zaria - rebook (recent), Sew-In Maintenance $300
- **Why picked:** due: sew_in:maintenance; last visit Traditional Sew-In on Nov 9 (23 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Sew-In Maintenance", "price_text": "$300", "is_their_usual": false, "why": "a maintenance visit a few weeks in keeps a sew-in neat and fresh", "about": "This includes a frontal, closure, and traditional sew in maintenance. We will wash and dry your hair, remove any form of lace, clean it up and reaply it. Topping it off with a hairstyle!"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (176 chars): Hair Queen LA: Hi Zaria! It's been about 3 weeks since your sew-in. Book a Sew-In Maintenance ($300) here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end

> **Email subject:** Time to refresh your sew-in, Zaria
>
> Hi Zaria,
> 
> It's been about 3 weeks since your Traditional Sew-In with us on Nov 9. A maintenance visit a few weeks in keeps a sew-in neat and fresh.
> 
> Our Sew-In Maintenance is $300, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196
> 
> We look forward to seeing you.

### 27. Valerie - winback (winback), Traditional Sew-In $350
- **Why picked:** win-back; last visit Traditional Sew-In on Aug 29 (95 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Traditional Sew-In", "price_text": "$350", "is_their_usual": true, "why": null, "about": "Includes a wash and blow dry before installation. Extensions are sewn onto braided hair for a full, secure style.\nBenefits\n• Long-lasting protective style\n• Adds volume and length\n• Versatile styling options"}, "offer": null, "featured": null, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (245 chars): Hair Queen LA: Hi Valerie! It's been about 3 months since your sew-in with us. Come in for a Traditional Sew-In ($350). We have openings this Thursday and Saturday. Book here: https://HairQueenLA.as.me/?appointmentType=74054262 Reply STOP to end

> **Email subject:** Welcome back to Hair Queen LA, Valerie
>
> Hi Valerie,
> 
> It's been about 3 months since your Traditional Sew-In with us on Aug 29.
> 
> Our Traditional Sew-In is $350. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74054262
> 
> Whenever you are ready, our team is happy to help you choose the look that fits you best. We'd love to see you again soon.

### 28. Cierra - winback (winback), Genie Ponytail $200
- **Why picked:** win-back; last visit K-Tip / I-Tip Maintenance on Aug 29 (95 days ago); visits in 12 months: 2
- **Policy:** OK - Allowed: SMS; channels: sms
- **Facts:** `{"recommend": {"service": "Genie Ponytail", "price_text": "$200", "is_their_usual": false, "why": null, "about": "1-2 bundles will be needed for this style."}, "offer": null, "featured": {"angle": "Holiday glam: be party-ready"}, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (270 chars): Hair Queen LA: Hi Cierra! It's been about 3 months since your K-tips / I-tips with us. Come in for a Genie Ponytail ($200), a nice pick for you. We have openings this Thursday and Saturday. Book here: https://HairQueenLA.as.me/?appointmentType=74055852 Reply STOP to end

### 29. Jasmine - winback (winback), Genie Ponytail $200
- **Why picked:** win-back; last visit Clip Ins on Aug 24 (100 days ago); visits in 12 months: 2
- **Policy:** OK - Allowed: SMS + email; channels: sms, email
- **Facts:** `{"recommend": {"service": "Genie Ponytail", "price_text": "$200", "is_their_usual": false, "why": null, "about": "1-2 bundles will be needed for this style."}, "offer": null, "featured": {"angle": "Holiday glam: be party-ready"}, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **SMS** (267 chars): Hair Queen LA: Hi Jasmine! It's been about 3 months since your clip-ins with us. Come in for a Genie Ponytail ($200), a nice pick for you. We have openings this Thursday and Saturday. Book anytime: https://HairQueenLA.as.me/?appointmentType=74055852 Reply STOP to end

> **Email subject:** Welcome back to Hair Queen LA, Jasmine
>
> Hi Jasmine,
> 
> It's been about 3 months since your Clip Ins with us on Aug 24. This week's theme: Holiday glam: be party-ready.
> 
> Our Genie Ponytail is $200, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74055852
> 
> We look forward to seeing you.

### 30. Zaria - winback (winback), Genie Ponytail $200
- **Why picked:** win-back; last visit Birthday Special: Wig Install & Makeup on Aug 24 (100 days ago); visits in 12 months: 1
- **Policy:** OK - Allowed: email; channels: email
- **Facts:** `{"recommend": {"service": "Genie Ponytail", "price_text": "$200", "is_their_usual": false, "why": null, "about": "1-2 bundles will be needed for this style."}, "offer": null, "featured": {"angle": "Holiday glam: be party-ready"}, "openings": {"text": "openings this Thursday and Saturday"}, "occasion": null}`
- **Outcome:** ready after 1 attempt(s); provider fake
- **Review:** pass (accuracy 5, relevance 5, tone 5)

> **Email subject:** Welcome back to Hair Queen LA, Zaria
>
> Hi Zaria,
> 
> It's been about 3 months since your Birthday Special: Wig Install & Makeup with us on Aug 24. This week's theme: Holiday glam: be party-ready.
> 
> Our Genie Ponytail is $200, and we think it would suit you. We have openings this Thursday and Saturday. You can book here: https://HairQueenLA.as.me/?appointmentType=74055852
> 
> It would be great to have you back in the chair.

