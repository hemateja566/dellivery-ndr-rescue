# Dellivery NDR Rescue — Discovery Note

**Forward Deployed Engineer · Pilot Build**  
**Status:** Draft · **Max 2 pages**

---

## 1. Users

| User | Need | Product response |
|------|------|------------------|
| Customer / recipient | Resolve failed COD delivery quickly, in their language | WhatsApp-style chat, clear choices, confirmation, STOP opt-out |
| NDR desk operator | See exceptions and intervene safely | Shipment filters, conversation history, takeover, action status |
| Ops manager | Know whether the pilot reduces RTO | Contacted, resolved, rescued, time-to-resolve, savings metrics |
| Dellivery eng team | Reliable, auditable TMS integration | Idempotent client, retries, event timeline, tests |

## 2. Today's process (manual)

The 40-person NDR desk in Gurugram calls customers from a spreadsheet. They reach ~35% of customers, usually after the courier has already marked the shipment for return. Each return-to-origin (RTO) costs the brand ₹150–₹200 in two-way freight. Brands are leaving over RTO rates.

## 3. Problem

~18% of COD orders fail first attempt (unreachable customer, wrong address, "not ordered", refusal). Manual calling is slow and expensive. When a failed shipment becomes RTO, the brand loses money and customer trust.

## 4. Product vision

Receive an NDR → contact customer via WhatsApp-style chat in their language → understand the issue → collect and validate a structured resolution → confirm with customer → write approved result back to TMS → expose to ops staff.

## 5. Scope

**In scope:** NDR ingestion, customer chat simulation, English/Hindi/Hinglish/Tamil, reason-specific conversation, reschedule, corrected address + pincode validation, landmark capture, prepaid switch where supported, refusal/RTO confirmation, one reminder, STOP opt-out, human takeover, TMS write-back, timeline, metrics, evaluation.

**Out of scope (5-day pilot):** Production WhatsApp Business onboarding, payment processing, refund/discount issuance, autonomous address changes without confirmation, live voice calling, carrier route optimization, generalized multi-agent platform.

## 6. Success metrics

| Metric | Definition | Guardrail |
|--------|-----------|-----------|
| Contacted | Unique NDR shipments with successful outbound attempt | Report delivered/failed separately |
| Resolved | Valid terminal outcome (not just a reply) | Don't count mere replies |
| Rescued | Confirmed successful TMS action preventing immediate RTO | Count only after TMS reconciliation |
| Rescue rate | Rescued ÷ eligible contacted | Show denominator + cohort date |
| Time to resolve | NDR creation → confirmed terminal outcome | Median + p90, not only average |
| Est. gross savings | Rescued × ₹150–₹200 | Label as estimate; subtract costs for net |

**RTO target:** Pilot brands down from 31% to below 24%. Re-attempt success above 70%. Median TTR under 2 hours.

## 7. Risks

Ambiguous customer intent, wrong slot, invalid pincode, duplicate TMS write, lost TMS response, customer opt-out, abusive/off-topic text, language mismatch, reminder fatigue, LLM outage, operator capacity.

## 8. Assumptions / open questions

- TMS sandbox base URL: `https://d2fx6o52qv8n2b.cloudfront.net`; create tenant via `POST /v1/sandbox/tenants`.
- Rate limit: 30 req/min per key; webhook drops events → poll.
- Idempotency-Key header supported by TMS for write dedup.
- Pincode serviceability endpoint exists; use before address write.
- Confirm the organizer's interpretation of the 5-day window (Dec 21–27 stated vs "Solo, 5 days" in brief).
