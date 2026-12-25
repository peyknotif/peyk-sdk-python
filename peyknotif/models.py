from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Any, Dict, List, Optional

from .errors import PeykValidationError

PLATFORMS = ("android", "ios", "web", "fcm", "apns", "webpush")
MAX_EXPLICIT_TARGETS = 1000
MAX_TTL = 28 * 24 * 3600
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass
class Notification:
    """All fields are optional, but a visible notification needs ``title`` or ``body``
    (or ``silent=True`` with ``data``). See the Peyk docs for per-platform support."""

    title: Optional[str] = None
    subtitle: Optional[str] = None
    body: Optional[str] = None
    image: Optional[str] = None
    icon: Optional[str] = None
    badge: Optional[int] = None
    sound: Optional[str] = None
    color: Optional[str] = None
    tag: Optional[str] = None
    collapse_key: Optional[str] = None
    channel_id: Optional[str] = None
    url: Optional[str] = None
    click_action: Optional[str] = None
    priority: Optional[str] = None
    ttl: Optional[int] = None
    silent: Optional[bool] = None
    mutable_content: Optional[bool] = None
    category: Optional[str] = None
    thread_id: Optional[str] = None
    interruption_level: Optional[str] = None
    style: Optional[str] = None
    actions: Optional[List[Dict[str, str]]] = None
    data: Optional[Dict[str, Any]] = None
    vibrate: Optional[List[int]] = None
    require_interaction: Optional[bool] = None
    dir: Optional[str] = None
    lang: Optional[str] = None
    timestamp: Optional[int] = None
    android: Optional[Dict[str, Any]] = None
    ios: Optional[Dict[str, Any]] = None
    web: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None}


NOTIFICATION_FIELDS = frozenset(f.name for f in fields(Notification))
_STR = ("title", "subtitle", "body", "icon", "sound", "tag", "collapse_key", "channel_id", "url", "click_action", "category", "thread_id", "dir", "lang")
_BOOL = ("silent", "mutable_content", "require_interaction")
_DICT = ("data", "android", "ios", "web")
_ENUMS = {
    "priority": ("normal", "high"),
    "interruption_level": ("passive", "active", "time-sensitive", "critical"),
    "style": ("default", "bigtext", "bigpicture", "inbox"),
}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_notification(notification) -> Dict[str, Any]:
    """Accept a ``Notification`` or a dict; return a validated plain dict (mirrors the server's rules)."""
    data = notification.to_dict() if isinstance(notification, Notification) else dict(notification or {})
    unknown = sorted(set(data) - NOTIFICATION_FIELDS)
    if unknown:
        raise PeykValidationError(f"unknown notification field(s): {', '.join(unknown)}")
    if not (data.get("title") or data.get("body") or (data.get("silent") and data.get("data"))):
        raise PeykValidationError("notification needs a title or body (or silent=True with data)")
    for key in _STR:
        if key in data and not isinstance(data[key], str):
            raise PeykValidationError(f"{key} must be a string")
    for key in _BOOL:
        if key in data and not isinstance(data[key], bool):
            raise PeykValidationError(f"{key} must be a boolean")
    for key in _DICT:
        if key in data and not isinstance(data[key], dict):
            raise PeykValidationError(f"{key} must be an object")
    if "image" in data and not (isinstance(data["image"], str) and data["image"].startswith("https://")):
        raise PeykValidationError("image must be an https URL")
    if "color" in data and not (isinstance(data["color"], str) and _COLOR_RE.match(data["color"])):
        raise PeykValidationError("color must look like #RRGGBB")
    for key, allowed in _ENUMS.items():
        if key in data and data[key] not in allowed:
            raise PeykValidationError(f"{key} must be one of: {', '.join(allowed)}")
    if "badge" in data and not _is_int(data["badge"]):
        raise PeykValidationError("badge must be an integer")
    if "timestamp" in data and not _is_int(data["timestamp"]):
        raise PeykValidationError("timestamp must be an integer")
    if "ttl" in data and not (_is_int(data["ttl"]) and 0 <= data["ttl"] <= MAX_TTL):
        raise PeykValidationError(f"ttl must be an integer between 0 and {MAX_TTL} seconds")
    if "vibrate" in data and not (isinstance(data["vibrate"], list) and all(_is_int(x) for x in data["vibrate"])):
        raise PeykValidationError("vibrate must be a list of integers (milliseconds)")
    if "actions" in data:
        actions = data["actions"]
        if not isinstance(actions, list) or len(actions) > 4:
            raise PeykValidationError("actions must be a list of at most 4 items")
        for action in actions:
            if not (isinstance(action, dict) and action.get("id") and action.get("title")):
                raise PeykValidationError("each action needs an id and a title")
    return data


def _as_list(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        return [value if isinstance(value, str) else value.decode()]
    return [str(v) for v in value]


def build_targets(targets=None, *, device_ids=None, user_ids=None, topics=None, tokens=None, all=False) -> Dict[str, Any]:
    """Build and validate the ``targets`` object. Pass a ready dict, or keyword arguments."""
    if targets is not None:
        source = dict(targets)
        unknown = sorted(set(source) - {"device_ids", "user_ids", "topics", "tokens", "all"})
        if unknown:
            raise PeykValidationError(f"unknown target field(s): {', '.join(unknown)}")
        device_ids, user_ids, topics = source.get("device_ids"), source.get("user_ids"), source.get("topics")
        tokens, all = source.get("tokens"), source.get("all", False)
    result: Dict[str, Any] = {}
    for key, value in (("device_ids", device_ids), ("user_ids", user_ids), ("topics", topics)):
        items = _as_list(value)
        if items:
            result[key] = items
    token_list = []
    for item in tokens or []:
        if not (isinstance(item, dict) and item.get("token") and item.get("platform") in PLATFORMS):
            raise PeykValidationError(f"each token needs a token and a platform in {PLATFORMS}")
        token_list.append({"platform": item["platform"], "token": item["token"]})
    if token_list:
        result["tokens"] = token_list
    if all:
        result["all"] = True
    if not result:
        raise PeykValidationError("no targets given")
    explicit = sum(len(result.get(k, [])) for k in ("device_ids", "user_ids", "topics", "tokens"))
    if explicit > MAX_EXPLICIT_TARGETS:
        raise PeykValidationError(f"too many explicit targets ({explicit} > {MAX_EXPLICIT_TARGETS}); use topics or all=True")
    return result


@dataclass
class SendResult:
    id: str
    status: str  # "queued" or "scheduled"
    duplicate: bool = False


@dataclass
class MessageStatus:
    id: str
    status: str  # queued, scheduled, fanout, sending, completed, failed
    total: int = 0
    sent: int = 0
    failed: int = 0
    pending: int = 0

    @property
    def done(self) -> bool:
        return self.status in ("completed", "failed")
