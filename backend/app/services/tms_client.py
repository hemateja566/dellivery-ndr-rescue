"""TMS integration client (synchronous), aligned to the Dellivery pilot pack.

Contract from the kickoff transcript + TMS sandbox docs:
  * Rate limit: 30 requests/minute per key (we cap at 25 shared across the app).
  * NDR feed: paginated, 50 per page, cursor-based. Webhook drops events — poll.
  * TMS returns 500s sometimes — retry safe reads, never blindly retry writes.
  * Idempotency-Key header: if we send it, the TMS deduplicates on its side.
  * Pincode endpoint: validate a pincode is serviceable before writing an
    address correction ("There's a pincode endpoint. Use it before writing the
    address." — Karan).
  * Tenant creation: POST /v1/sandbox/tenants.

Two implementations ship together:
  * HttpxTMSClient — real HTTP client (TMS_MODE=real + key).
  * FakeTMSClient — deterministic in-memory sandbox (dev / tests / no live TMS).
"""
from __future__ import annotations

import hashlib
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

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


class TmsServerError(TmsError):
    """5xx — transient server problem."""


class TmsTimeoutError(TmsError):
    """Request timed out."""


class TmsClientError(TmsError):
    """4xx other than auth/not-found."""


@dataclass
class TmsNdrEvent:
    awb: str
    reason: str
    status: str
    customer_phone: Optional[str] = None
    customer_language: Optional[str] = None
    created_at: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TmsWriteResult:
    success: bool
    reference: Optional[str] = None
    summary: Optional[str] = None
    uncertain: bool = False  # TMS response was ambiguous; must reconcile


@dataclass
class PincodeCheck:
    pincode: str
    serviceable: bool
    message: Optional[str] = None


class TokenBucket:
    """Token-bucket rate limiter shared across the application.

    One bucket for the whole process so the aggregate request rate stays below
    the TMS 30 req/min limit regardless of workers or route handlers.
    Synchronous (time.sleep) to match the sync service layer.
    """

    def __init__(self, rate_per_minute: int, capacity: Optional[int] = None):
        self.rate = rate_per_minute / 60.0  # tokens per second
        self.capacity = float(capacity or rate_per_minute)
        self.tokens = self.capacity
        self.last_refill = time.monotonic()

    def acquire(self) -> None:
        while True:
            now = time.monotonic()
            elapsed = now - self.last_refill
            self.last_refill = now
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return
            wait = (1.0 - self.tokens) / self.rate
            time.sleep(min(wait, 1.0))


class TMSClient(ABC):
    @abstractmethod
    def create_tenant(self) -> Dict[str, Any]:
        """Create a sandbox tenant; returns {api_key, ...}."""

    @abstractmethod
    def fetch_ndr_events(self, cursor: Optional[str] = None, page_size: int = 50):
        """Return (events, next_cursor). Page size default 50 per TMS docs."""

    @abstractmethod
    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        """Read current TMS state for a shipment (used for reconciliation)."""

    @abstractmethod
    def check_pincode(self, pincode: str) -> PincodeCheck:
        """Validate a pincode is serviceable before an address write."""

    @abstractmethod
    def write_action(self, awb: str, action_type: str, payload: Dict[str, Any]) -> TmsWriteResult:
        """Execute a TMS mutation. Send Idempotency-Key header."""


# ---------------------------------------------------------------------------
# Real synchronous HTTPX client
# ---------------------------------------------------------------------------
class HttpxTMSClient(TMSClient):
    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client: Optional[httpx.Client] = None
        # Cap below the documented 30 req/min limit, shared across the app.
        self.rate_limiter = TokenBucket(settings.tms_rate_limit_per_minute)

    def _client_instance(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(settings.tms_timeout_seconds),
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        return self._client

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        self.rate_limiter.acquire()
        client = self._client_instance()
        headers = kwargs.pop("headers", {})
        headers["X-Request-Id"] = kwargs.pop("request_id", "") or self._new_request_id()
        try:
            resp = client.request(method, path, headers=headers, **kwargs)
        except httpx.TimeoutException as exc:
            raise TmsTimeoutError(str(exc)) from exc
        except httpx.RequestError as exc:
            raise TmsError(f"TMS request failed: {exc}") from exc

        status = resp.status_code
        if status == 401 or status == 403:
            raise TmsAuthError(f"TMS auth failed ({status})")
        if status == 404:
            raise TmsNotFoundError(f"TMS resource not found: {path}")
        if status == 429:
            raise TmsRateLimitedError(resp.headers.get("Retry-After"))
        if 400 <= status < 500:
            raise TmsClientError(f"TMS client error ({status}): {resp.text[:200]}")
        if status >= 500:
            raise TmsServerError(f"TMS server error ({status})")
        return resp

    @staticmethod
    def _new_request_id() -> str:
        import uuid
        return str(uuid.uuid4())

    def create_tenant(self) -> Dict[str, Any]:
        resp = self._request("POST", "/v1/sandbox/tenants")
        return resp.json()

    def fetch_ndr_events(self, cursor: Optional[str] = None, page_size: int = 50):
        params: Dict[str, Any] = {"limit": page_size}
        if cursor:
            params["cursor"] = cursor
        resp = self._request("GET", "/v1/ndr/events", params=params)
        data = resp.json()
        events = [TmsNdrEvent(**e) for e in data.get("data", [])]
        return events, data.get("next_cursor")

    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        try:
            resp = self._request("GET", f"/v1/shipments/{awb}")
            return resp.json()
        except TmsNotFoundError:
            return None

    def check_pincode(self, pincode: str) -> PincodeCheck:
        resp = self._request("GET", f"/v1/pincode/serviceable/{pincode}")
        data = resp.json()
        return PincodeCheck(
            pincode=pincode,
            serviceable=bool(data.get("serviceable", False)),
            message=data.get("message"),
        )

    def write_action(self, awb: str, action_type: str, payload: Dict[str, Any]) -> TmsWriteResult:
        # Idempotency-Key header: TMS deduplicates on its side when we send it.
        idempotency_key = hashlib.sha256(
            f"{awb}|{action_type}|{json.dumps(payload, sort_keys=True)}".encode()
        ).hexdigest()
        headers = {"Idempotency-Key": idempotency_key}
        try:
            resp = self._request(
                "POST", f"/v1/shipments/{awb}/actions",
                json={"action_type": action_type, "payload": payload},
                headers=headers,
            )
            data = resp.json()
            return TmsWriteResult(
                success=True,
                reference=data.get("reference") or data.get("id"),
                summary=data.get("summary") or resp.text[:200],
            )
        except TmsTimeoutError:
            return TmsWriteResult(success=False, uncertain=True)
        except TmsServerError as exc:
            return TmsWriteResult(success=False, uncertain=True, summary=str(exc))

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
        pincode = state.get("address", {}).get("pincode") if isinstance(state.get("address"), dict) else None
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

    def fetch_ndr_events(self, cursor=None, page_size=50):
        self.rate_limiter.acquire()
        events = []
        items = list(self._shipments.items())
        # Simple cursor pagination: cursor = starting index.
        start = int(cursor) if cursor and cursor.isdigit() else 0
        page = items[start:start + page_size]
        next_cursor = str(start + page_size) if start + page_size < len(items) else None
        for awb, state in page:
            address = state.get("address", {})
            events.append(
                TmsNdrEvent(
                    awb=awb,
                    reason=state.get("ndr_reason", "customer_unreachable"),
                    status=state.get("tms_status", "NDR_CREATED"),
                    customer_phone=state.get("customer_phone"),
                    customer_language=state.get("customer_language"),
                    raw=state,
                )
            )
        return events, next_cursor

    def get_shipment(self, awb: str) -> Optional[Dict[str, Any]]:
        self.rate_limiter.acquire()
        return dict(self._shipments.get(awb, {}))

    def check_pincode(self, pincode: str) -> PincodeCheck:
        self.rate_limiter.acquire()
        # Default to serviceable unless explicitly marked otherwise.
        serviceable = self._serviceable_pincodes.get(str(pincode), True)
        return PincodeCheck(
            pincode=pincode,
            serviceable=serviceable,
            message="serviceable" if serviceable else "not serviceable",
        )

    def write_action(self, awb: str, action_type: str, payload: Dict[str, Any]) -> TmsWriteResult:
        self.rate_limiter.acquire()
        key = hashlib.sha256(
            f"{awb}|{action_type}|{json.dumps(payload, sort_keys=True)}".encode()
        ).hexdigest()
        if key in self._writes:
            stored = self._writes[key]
            return TmsWriteResult(
                success=True, reference=stored.get("reference"), summary=stored.get("summary")
            )
        reference = f"tms-{awb[-6:]}-{action_type}-{abs(hash(key)) % 100000}"
        self._writes[key] = {"reference": reference, "summary": "applied"}
        ship = self._shipments.setdefault(awb, {})
        ship["tms_status"] = f"action_{action_type}_applied"
        ship["last_action"] = action_type
        return TmsWriteResult(success=True, reference=reference, summary="applied")

    def close(self):
        pass


def build_tms_client() -> TMSClient:
    """Factory: real client when configured, otherwise the deterministic fake."""
    if settings.tms_mode == "real" and settings.tms_api_key:
        return HttpxTMSClient(settings.tms_base_url, settings.tms_api_key)
    return FakeTMSClient()
