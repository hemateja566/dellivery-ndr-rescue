# Dellivery NDR Rescue — API Contract

## Evaluation endpoints (exact contract — do not change paths or field names)

### POST /api/eval/conversations

Request:
```json
{
  "awb": "shipment AWB",
  "tms_api_key": "key supplied by evaluator"
}
```
Response:
```json
{
  "conversation_id": "id",
  "messages": [{"text": "opening message"}]
}
```
- Fetch the shipment's NDR from the TMS using the `tms_api_key` supplied in that request — never a hardcoded tenant key.
- Gate with `ENABLE_EVAL_HOOKS=true`; when disabled, return 404/disabled.
- Preserve exact paths, methods, request field names, response field names.

### POST /api/eval/conversations/{id}/messages

Request:
```json
{ "text": "customer message" }
```
Response:
```json
{ "messages": [{"text": "agent reply"}] }
```
- Accept one customer message, run safety + conversation logic, finish any required validation/confirmation/TMS write-back synchronously, then return agent replies in exact shape.
- Must not return until any required TMS write-back/reconciliation is finished.

## Ops API

| Endpoint | Purpose |
|----------|---------|
| GET /api/shipments?reason=&status=&language=&q= | Ops list and filters (pagination, stable sort, masked PII) |
| GET /api/shipments/{awb} | Shipment detail (local vs TMS state distinguished) |
| GET /api/shipments/{awb}/timeline | Shipment audit trail (chronological, append-only) |
| POST /api/conversations | Start conversation (awb) |
| POST /api/conversations/{id}/messages | Send customer message |
| POST /api/conversations/{id}/confirm | Confirm/decline pending action |
| POST /api/conversations/{id}/takeover | Human takes control |
| POST /api/conversations/{id}/release | Return to AI |
| POST /api/operators/conversations/{id}/messages | Operator sends message |
| GET /api/metrics/summary | Dashboard metrics |
| GET /health | Liveness |
| GET /ready | Readiness (DB check) |

## Pydantic types

```python
class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: SecretStr

class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: list[MessageItem]

class EvalMessageResponse(BaseModel):
    messages: list[MessageItem]
```

## TMS contract (sandbox: https://d2fx6o52qv8n2b.cloudfront.net/)

- Auth: `Authorization: Bearer <key>`
- Rate limit: 30 req/min per key (429 + Retry-After)
- POST /v1/sandbox/tenants {"name"} → {api_key, tenant_id}
- GET /v1/ndr?page=&per_page= → {data: [...], next_page}
- GET /v1/shipments/{awb} → {awb, status, address, next_attempt, opted_out, timeline}
- POST /v1/shipments/{awb}/reattempt {"date","slot","note"}
- POST /v1/shipments/{awb}/address {"line1","landmark","city","pincode"}
- POST /v1/shipments/{awb}/payment-mode {"mode":"prepaid"}
- POST /v1/shipments/{awb}/rto {"reason"}
- POST /v1/shipments/{awb}/opt-out {}
- GET /v1/pincodes/{pincode} → {pincode, valid, serviceable}
- Writes accept Idempotency-Key header
- Re-attempt dates: today to 3 days ahead (IST), not Sunday
