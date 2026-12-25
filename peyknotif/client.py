from __future__ import annotations

import os
import time
import uuid
import warnings
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import quote, urlsplit

import requests

from ._version import __version__
from .errors import (
    PeykConnectionError,
    PeykError,
    PeykValidationError,
    error_for_status,
)
from .models import (
    PLATFORMS,
    MessageStatus,
    Notification,
    SendResult,
    build_targets,
    normalize_notification,
)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_RETRY_WAIT = 60.0


def _format_send_at(value) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:  # the API works in UTC
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value:
        return value
    raise PeykValidationError("send_at must be a datetime or an ISO 8601 string")


def _path(value: str) -> str:
    return quote(str(value), safe="")


class PeykClient:
    """Synchronous client for the Peyk delivery API.

    Use a **secret** key (``sk_live_...``) on your server to send notifications and read
    status/balance. A **public** key (``pk_live_...``) can only register devices and topics.
    Values default to the ``PEYK_URL`` and ``PEYK_SK`` (or ``PEYK_PK``) environment variables.
    """

    def __init__(self, api_key=None, base_url=None, *, timeout=10.0, max_retries=3, validate=True, session=None):
        self.api_key = (api_key or os.environ.get("PEYK_SK") or os.environ.get("PEYK_PK") or "").strip()
        self.base_url = (base_url or os.environ.get("PEYK_URL") or "").strip().rstrip("/")
        if not self.api_key:
            raise PeykValidationError("api_key is required (or set PEYK_SK / PEYK_PK)")
        if not self.base_url.startswith(("http://", "https://")):
            raise PeykValidationError("base_url is required, e.g. https://api.peyknotif.ir (or set PEYK_URL)")
        parts = urlsplit(self.base_url)
        if parts.scheme == "http" and parts.hostname not in _LOCAL_HOSTS:
            warnings.warn("base_url is not HTTPS; the API key would be sent in clear text", stacklevel=2)
        if not float(timeout) > 0 or int(max_retries) < 0:
            raise PeykValidationError("timeout must be > 0 and max_retries >= 0")
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.validate = bool(validate)
        self._session = session or requests.Session()
        self._session.headers.update(
            {"Authorization": f"Bearer {self.api_key}", "User-Agent": f"peyknotif-python/{__version__}", "Accept": "application/json"}
        )
        self._sleep = time.sleep

    # ---- lifecycle ----------------------------------------------------------------------

    @classmethod
    def from_env(cls, **kwargs) -> "PeykClient":
        return cls(**kwargs)

    def close(self) -> None:
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __repr__(self):  # never print the key
        return f"PeykClient(base_url={self.base_url!r}, key={self.api_key[:8]}…)"

    @property
    def is_public_key(self) -> bool:
        return self.api_key.startswith("pk_")

    # ---- sending (secret key) -----------------------------------------------------------

    def send(self, targets, notification, *, send_at=None, idempotency_key: Optional[str] = None) -> SendResult:
        """Send a notification. A random ``Idempotency-Key`` is generated when none is given,
        so automatic retries can never deliver the message twice."""
        self._require_secret("send")
        body: Dict[str, Any] = {
            "targets": build_targets(targets) if self.validate else dict(targets),
            "notification": normalize_notification(notification) if self.validate else _plain(notification),
        }
        if send_at is not None:
            body["send_at"] = _format_send_at(send_at)
        key = idempotency_key or uuid.uuid4().hex
        if len(key) > 128:
            raise PeykValidationError("idempotency_key must be at most 128 characters")
        status, data = self._request("POST", "/v1/send", json=body, headers={"Idempotency-Key": key})
        return SendResult(id=data["id"], status=data["status"], duplicate=bool(data.get("duplicate")) or status == 200)

    def send_to_user(self, user_ids: Union[str, Iterable[str]], **fields) -> SendResult:
        """``send_to_user("42", title="سلام", body="دنیا", data={...}, idempotency_key=..., send_at=...)``"""
        return self._send_with(build_targets(user_ids=user_ids), fields)

    def send_to_device(self, device_ids: Union[str, Iterable[str]], **fields) -> SendResult:
        return self._send_with(build_targets(device_ids=device_ids), fields)

    def send_to_topic(self, topics: Union[str, Iterable[str]], **fields) -> SendResult:
        return self._send_with(build_targets(topics=topics), fields)

    def send_to_tokens(self, tokens: List[Dict[str, str]], **fields) -> SendResult:
        """Raw tokens without prior registration: ``[{"platform": "android", "token": "..."}]``."""
        return self._send_with(build_targets(tokens=tokens), fields)

    def send_to_all(self, **fields) -> SendResult:
        return self._send_with(build_targets(all=True), fields)

    def _send_with(self, targets, fields) -> SendResult:
        send_at = fields.pop("send_at", None)
        idem = fields.pop("idempotency_key", None)
        notification = fields.pop("notification", None)
        if notification is not None and fields:
            raise PeykValidationError("pass either notification=... or individual fields, not both")
        return self.send(targets, notification if notification is not None else fields, send_at=send_at, idempotency_key=idem)

    def get_message(self, message_id: str) -> MessageStatus:
        self._require_secret("get_message")
        _, data = self._request("GET", f"/v1/messages/{_path(message_id)}")
        return MessageStatus(
            id=data["id"],
            status=data["status"],
            total=data.get("total", 0),
            sent=data.get("sent", 0),
            failed=data.get("failed", 0),
            pending=data.get("pending", 0),
        )

    def wait_for_message(self, message_id: str, *, timeout: float = 60.0, interval: float = 1.0) -> MessageStatus:
        """Poll until the message is ``completed`` or ``failed`` (or raise ``TimeoutError``)."""
        deadline = time.monotonic() + timeout
        while True:
            status = self.get_message(message_id)
            if status.done:
                return status
            if time.monotonic() + interval > deadline:
                raise TimeoutError(f"message {message_id} still {status.status} after {timeout}s")
            self._sleep(interval)

    def balance(self) -> int:
        """Remaining credits."""
        self._require_secret("balance")
        _, data = self._request("GET", "/v1/balance")
        return int(data["credits"])

    # ---- devices (public or secret key) -------------------------------------------------

    def register_device(self, platform, token, *, user_id=None, locale=None, topics=None, device_id=None) -> str:
        """Register or update a device; returns its ``device_id``. Re-registering is safe."""
        if platform not in PLATFORMS:
            raise PeykValidationError(f"platform must be one of {PLATFORMS}")
        if not token or not isinstance(token, str):
            raise PeykValidationError("token is required")
        body: Dict[str, Any] = {"platform": platform, "token": token}
        for key, value in (("user_id", user_id), ("locale", locale), ("device_id", device_id)):
            if value:
                body[key] = str(value)
        if topics:
            body["topics"] = [str(t) for t in topics]
        _, data = self._request("POST", "/v1/devices", json=body)
        return data["device_id"]

    def delete_device(self, device_id: str) -> None:
        self._request("DELETE", f"/v1/devices/{_path(device_id)}")

    def subscribe(self, device_id: str, topic: str) -> None:
        self._request("POST", f"/v1/devices/{_path(device_id)}/topics/{_path(topic)}")

    def unsubscribe(self, device_id: str, topic: str) -> None:
        self._request("DELETE", f"/v1/devices/{_path(device_id)}/topics/{_path(topic)}")

    # ---- internals ----------------------------------------------------------------------

    def _require_secret(self, operation: str) -> None:
        if self.is_public_key:
            raise PeykValidationError(f"{operation}() needs a secret key (sk_...); public keys (pk_...) can only register devices")

    def _request(self, method, path, *, json=None, headers=None):
        url = self.base_url + path
        attempt = 0
        while True:
            error: PeykError
            try:
                response = self._session.request(method, url, json=json, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                error = PeykConnectionError(f"could not reach Peyk: {exc}")
                wait = None
            else:
                try:
                    if response.status_code < 300:
                        return response.status_code, _json(response) if response.content else {}
                    error = _error_from(response)
                    wait = error.retry_after
                finally:
                    response.close()
            retryable = isinstance(error, PeykConnectionError) or error.status == 429 or (error.status or 0) >= 500
            if not retryable or attempt >= self.max_retries:
                raise error
            self._sleep(min(wait if wait is not None else 2 ** attempt, MAX_RETRY_WAIT))
            attempt += 1


def _plain(notification) -> Dict[str, Any]:
    return notification.to_dict() if isinstance(notification, Notification) else dict(notification)


def _json(response):
    try:
        return response.json()
    except ValueError:
        raise PeykError("Peyk returned a non-JSON response", status=response.status_code)


def _error_from(response) -> PeykError:
    code = message = None
    try:
        detail = response.json().get("error") or {}
        code, message = detail.get("code"), detail.get("message")
    except Exception:
        pass
    retry_after = None
    try:
        retry_after = max(0.0, float(response.headers.get("Retry-After")))
    except (TypeError, ValueError):
        pass
    cls = error_for_status(response.status_code)
    return cls(message or response.reason or "request failed", status=response.status_code, code=code, retry_after=retry_after)
