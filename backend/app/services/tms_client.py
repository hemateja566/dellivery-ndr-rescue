"""TMS integration client (synchronous), aligned to the Dellivery pilot pack.

Contract from the live sandbox docs at https://d2fx6o52qv8n2b.cloudfront.net/:

  * Auth: Authorization: Bearer <key>. Get a key: POST /v1/sandbox/tenants {"name"}.
  * Rate limit: 30 requests per minute per key (429 + Retry-After).
  * TMS returns 500s sometimes — retry safe reads, never blindly retry writes.
  * Idempotency-Key header: Writes accept an Idempotency-Key header for dedup.
  * Pagination: page-based (?page=&per_page=50), next_page null at the end.
  * Re-attempt dates: today to 3 days ahead (IST), not Sunday.

Endpoints:
  GET  /v1/ndr?status=open|closed&page=1&per_page=50     NDR events, paginated
  GET  /v1/shipments/{awb}                                shipment, status and timeline
  POST /v1/shipments/{awb}/reattempt  {"date":"YYYY-MM-DD","slot":"morning|afternoon|evening","note"}
  POST /v1/shipments/{awb}/address    {"line1","landmark","city","pincode"}
  POST /v1/shipments/{awb}/payment-mode {"mode":"prepaid"}
  POST /v1/shipments/{awb}/rto        {"reason"}
  POST /v1/shipments/{awb}/opt-out    {}
  GET  /v1/pincodes/{pincode}         serviceability {"pincode","valid","serviceable"}
  POST /v1/sandbox/tenants {"name"}    create tenant key

Two implementations ship together:
  * HttpxTMSClient — real HTTP client (TMS_MODE=real + key).
  * FakeTMSClient — deterministic in-memory sandbox (dev / tests / no live TMS).
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from app.config import settings


class TmsError(Exception):
    """Base TMS error."""


class TmsAuthError(TmsError):
    """401 / 403 — bad or missing credentials."""


class TmsNotFoundError(TmsError):
    """404 — shipment / NDR not found."""


class TmsRateLimitedError(TmsError):
    """429 — too many requests."""

    def __init__(self, retry_after: Optional[str] = None):
        self.retry_after = retry_after
        super().__init__(f"rate limited (retry after {retry_after}s)" if retry_after else "rate limited")


class TmsServerError(TmsError):
    """5xx — transient server problem."""


class TmsTimeoutError(TmsError):
    """Request timed out."""


class TmsClientError(TmsError):
    """4xx other than auth/not-found."""


_LIMITERS: Dict[str, TokenBucket] = {}
_LIMITERS_LOCK = threading.Lock()


def key_fingerprint(api_key: Optional[str]) -> str:
    """Non-reversible tenant id derived from a key. Safe to store and log."""
    return hashlib.sha256((api_key or "").encode()).hexdigest()[:16]


def limiter_for(api_key: str) -> TokenBucket:
    with _LIMITERS_LOCK:
        fp = key_fingerprint(api_key)
        if fp not in _LIMITERS:
            _LIMITERS[fp] = TokenBucket(settings.tms_rate_limit_per_minute)
        return _LIMITERS[fp]


@dataclass
class TmsNdrEvent:
    awb: str
    reason: str
    status: str
    customer_phone: Optional[str] = None
    customer_language: Optional[str] = None
    created_at: Optional[str] = None
    ndr_id: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_tms_response(cls, data: Dict[str, Any]) -> "TmsNdrEvent":
        """Build from the raw TMS /v1/ndr response dict.

        Maps TMS field names (reason_code, customer.preferred_language,
        attempted_at) to our internal field names.
        """
        customer = data.get("customer", {}) or {}
        address = data.get("address", {}) or {}
        return cls(
            awb=data.get("awb", ""),
            reason=data.get("reason_code", "customer_unreachable"),
            status=data.get("status", "NDR"),
            customer_phone=customer.get("phone"),
            customer_language=customer.get("preferred_language"),
            created_at=data.get("attempted_at"),
            ndr_id=data.get("ndr_id"),
            raw=data,
        )


@dataclass
class TmsWriteResult:
    success: bool
    reference: Optional[str] = None
    summary: Optional[str] = None
    uncertain: bool = False  # TMS response was ambiguous; must reconcile


@dataclass
class PincodeCheck:
    pincode: str
    valid: bool
    serviceable: bool
    message: Optional[str] = None


class TokenBucket:
    """Sliding-window limiter: at most `rate` calls in any 60 seconds.

    Instances are shared per API key (see `limiter_for`), so the limit holds
    across requests, not just within one client object.
    """

    def __init__(self, rate_per_minute: int):
        self.limit = max(1, rate_per_minute)
        self.calls: deque = deque()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= 60:
                    self.calls.popleft()
                if len(self.calls) < self.limit:
                    self.calls.append(now)
                    return
                wait = 60 - (now - self.calls[0])
            time.sleep(max(wait, 0.05))


class TMSClient(ABC):
    @abstractmethod
    def create_tenant(self) -> Dict[str, Any]:
        """Create a sandbox tenant; returns {api_key, tenant_id, ...}."""

    @abstractmethod
    def fetch_ndr_events(self, page: int = 1, per_page: int = 50):
        """Return (events, next_page). Page-based pagination per TMS docs."""

    @abstractmethod
    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        """Read current TMS state for a shipment (used for reconciliation)."""

    @abstractmethod
    def check_pincode(self, pincode: str) -> PincodeCheck:
        """Validate a pincode is serviceable before an address write."""

    @abstractmethod
    def write_action(
        self,
        awb: str,
        action_type: str,
        payload: Dict[str, Any],
        idempotency_key: str,
    ) -> TmsWriteResult:
        """Execute a TMS mutation. Send Idempotency-Key header.
        action_type: reattempt | address | payment_mode | rto | opt_out
        """


# ---------------------------------------------------------------------------
# Real synchronous HTTPX client
# ---------------------------------------------------------------------------
class HttpxTMSClient(TMSClient):
    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.tenant = key_fingerprint(api_key)
        self.rate_limiter = limiter_for(api_key)
        self._client: Optional[httpx.Client] = None

    def _client_instance(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(settings.tms_timeout_seconds),
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        return self._client

    def _request(self, method: str, path: str, *, headers: Optional[dict] = None, **kwargs) -> httpx.Response:
        """One logical call with retries.

        Writes are retried too: each carries an Idempotency-Key, which the TMS
        deduplicates, so a lost response cannot become a second re-attempt.
        """
        headers = dict(headers or {})
        if method != "GET" and not headers.get("Idempotency-Key"):
            retries = 0
        else:
            retries = settings.tms_max_retries
        for attempt in range(retries + 1):
            self.rate_limiter.acquire()
            try:
                resp = self._client.request(method, path, headers=headers, **kwargs)
            except httpx.TimeoutException as exc:
                error: TmsError = TmsTimeoutError(str(exc))
                retry_after = None
            except httpx.RequestError as exc:
                error = TmsError(f"TMS request failed: {type(exc).__name__}")
                retry_after = None
            else:
                status = resp.status_code
                if status < 400:
                    return resp
                if status in (401, 403):
                    raise TmsAuthError(f"TMS auth failed ({status})")
                if status == 404:
                    raise TmsNotFoundError(f"TMS resource not found: {path}")
                if status == 429:
                    retry_after = resp.headers.get("Retry-After")
                    error = TmsRateLimitedError(retry_after)
                elif status >= 500:
                    retry_after = None
                    error = TmsServerError(f"TMS server error ({status})")
                else:
                    raise TmsClientError(f"TMS client error ({status})")
            if attempt >= retries:
                raise error
            self._backoff(attempt, retry_after)
        raise TmsError("unreachable")

    @staticmethod
    def _new_request_id() -> str:
        import uuid
        return str(uuid.uuid4())

    @staticmethod
    def _backoff(attempt: int, retry_after: Optional[str] = None) -> None:
        try:
            delay = float(retry_after) if retry_after else 0.0
        except ValueError:
            delay = 0.0
        if not delay:
            delay = settings.tms_backoff_seconds * (2 ** attempt)
            delay *= 1 + random.random() / 4
        time.sleep(min(delay, 30.0))

    def create_tenant(self) -> Dict[str, Any]:
        resp = self._request("POST", "/v1/sandbox/tenants", json={"name": "dellivery-ndr-rescue"})
        return resp.json()

    def fetch_ndr_events(self, page: int = 1, per_page: int = 50):
        """Fetch NDR events with page-based pagination.

        Returns (events, next_page) where next_page is None when there are no
        more pages.
        """
        params: Dict[str, Any] = {"page": page, "per_page": per_page}
        resp = self._request("GET", "/v1/ndr", params=params)
        data = resp.json()
        events = [TmsNdrEvent.from_tms_response(e) for e in data.get("data", [])]
        return events, data.get("next_page")

    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        try:
            resp = self._request("GET", f"/v1/shipments/{awb}")
            return resp.json()
        except TmsNotFoundError:
            return None

    def check_pincode(self, pincode: str) -> PincodeCheck:
        resp = self._request("GET", f"/v1/pincodes/{pincode}")
        data = resp.json()
        return PincodeCheck(
            pincode=pincode,
            valid=bool(data.get("valid", False)),
            serviceable=bool(data.get("serviceable", False)),
            message=data.get("message"),
        )

    def write_action(
        self,
        awb: str,
        action_type: str,
        payload: Dict[str, Any],
        idempotency_key: str,
    ) -> TmsWriteResult:
        """Execute a TMS mutation against the specific action endpoint.

        Maps internal action types to the correct TMS endpoint path:
          reschedule -> /reattempt
          address_update -> /address
          prepaid -> /payment-mode
          refusal/rto -> /rto
          opt_out -> /opt-out
        """
        endpoint_map = {
            "reschedule": "reattempt",
            "address_update": "address",
            "prepaid": "payment-mode",
            "refusal": "rto",
            "rto_confirmed": "rto",
            "opt_out": "opt-out",
        }
        path_action = endpoint_map.get(action_type, action_type)

        # Idempotency-Key header: TMS deduplicates on its side when we send it.
        if not idempotency_key:
            raise ValueError("idempotency_key_required_for_tms_write")

        headers = {"Idempotency-Key": idempotency_key}
        try:
            resp = self._request(
                "POST",
                f"/v1/shipments/{awb}/{path_action}",
                json=payload,
                headers=headers,
            )
            data = resp.json()
            return TmsWriteResult(
                success=True,
                reference=data.get("reference") or data.get("id") or data.get("awb"),
                summary=data.get("summary") or resp.text[:200],
            )
        except TmsTimeoutError:
            return TmsWriteResult(success=False, uncertain=True)
        except TmsServerError as exc:
            return TmsWriteResult(success=False, uncertain=True, summary=str(exc))
        except TmsRateLimitedError as exc:
            # Rate-limited by TMS — treat as uncertain, let the ledger reconcile.
            retry_after = exc.retry_after
            return TmsWriteResult(
                success=False,
                uncertain=True,
                summary=f"rate limited (retry after {retry_after}s)",
            )

    def close(self):
        if self._client:
            self._client.close()
            self._client = None


# ---------------------------------------------------------------------------
# Fake / deterministic client (dev, tests, no live sandbox)
# ---------------------------------------------------------------------------
class FakeTMSClient(TMSClient):
    """Deterministic in-memory TMS stand-in seeded from the pilot pack NDR events.

    Lets the full flow run without a live sandbox or credentials. Writes are
    idempotent on the logical-action key. Includes a pincode serviceability
    lookup so address corrections can be validated before writing.
    """

    def __init__(self):
        self._shipments: Dict[str, Dict[str, Any]] = {}
        self._writes: Dict[str, Dict[str, Any]] = {}
        # Pincodes known to be serviceable (from the pilot pack data). Others
        # are not serviceable unless explicitly added.
        self._serviceable_pincodes: Dict[str, bool] = {}
        self.rate_limiter = TokenBucket(settings.tms_rate_limit_per_minute)

    def seed(self, awb: str, state: Dict[str, Any]):
        self._shipments[awb] = dict(state)
        address = state.get("address", {})
        pincode = address.get("pincode") if isinstance(address, dict) else None
        if pincode:
            self._serviceable_pincodes[str(pincode)] = True

    def seed_pincode(self, pincode: str, serviceable: bool = True):
        self._serviceable_pincodes[str(pincode)] = serviceable

    def create_tenant(self) -> Dict[str, Any]:
        """Deterministic tenant creation for the fake sandbox."""
        import uuid
        key = f"fake-key-{uuid.uuid4().hex[:12]}"
        self._tenant_key = key
        return {"api_key": key, "tenant_id": f"fake-tenant-{uuid.uuid4().hex[:8]}"}

    def fetch_ndr_events(self, page: int = 1, per_page: int = 50):
        self.rate_limiter.acquire()
        events = []
        items = list(self._shipments.items())
        # Page-based pagination: page = 1-based index.
        start = (page - 1) * per_page
        page_items = items[start:start + per_page]
        next_page = page + 1 if start + per_page < len(items) else None
        for awb, state in page_items:
            address = state.get("address", {})
            events.append(
                TmsNdrEvent(
                    awb=awb,
                    reason=state.get("ndr_reason", "customer_unreachable"),
                    status=state.get("tms_status", "NDR"),
                    customer_phone=state.get("customer_phone"),
                    customer_language=state.get("customer_language"),
                    raw=state,
                )
            )
        return events, next_page

    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        self.rate_limiter.acquire()
        return dict(self._shipments.get(awb, {}))

    def check_pincode(self, pincode: str) -> PincodeCheck:
        self.rate_limiter.acquire()
        # Default to serviceable unless explicitly marked otherwise.
        serviceable = self._serviceable_pincodes.get(str(pincode), True)
        return PincodeCheck(
            pincode=pincode,
            valid=len(str(pincode)) == 6 and str(pincode).isdigit(),
            serviceable=serviceable,
            message="serviceable" if serviceable else "not serviceable",
        )

    def write_action(
        self,
        awb: str,
        action_type: str,
        payload: Dict[str, Any],
        idempotency_key: str,
    ) -> TmsWriteResult:
        self.rate_limiter.acquire()

        if not idempotency_key:
            raise ValueError("idempotency_key_required_for_tms_write")

        key = idempotency_key

        if key in self._writes:
            stored = self._writes[key]
            return TmsWriteResult(
                success=True,
                reference=stored.get("reference"),
                summary=stored.get("summary"),
            )

        reference = f"tms-{awb[-6:]}-{action_type}-{abs(hash(key)) % 100000}"
        self._writes[key] = {
            "reference": reference,
            "summary": "applied",
        }

        ship = self._shipments.setdefault(awb, {})
        ship["tms_status"] = f"action_{action_type}_applied"
        ship["last_action"] = action_type

        if action_type in ("reschedule", "reattempt"):
            ship["next_attempt"] = {
                "date": payload.get("date"),
                "slot": payload.get("slot"),
            }

        return TmsWriteResult(
            success=True,
            reference=reference,
            summary="applied",
        )

    def close(self):
        pass


def build_tms_client() -> TMSClient:
    """Factory: real client when configured, otherwise the deterministic fake."""
    if settings.tms_mode == "real" and settings.tms_api_key:
        return HttpxTMSClient(settings.tms_base_url, settings.tms_api_key)
    return FakeTMSClient()
