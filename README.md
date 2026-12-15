# peyk-sdk-python

Python client for the Peyk delivery API: send push notifications to Android, iOS and Web from your server, and register devices from Python apps. It is a thin, dependency-light layer (only `requests`) with validation, safe retries and typed results.

**Author:** CyberHuginn  
**Organization:** Fardad Noavar  
**Website:** [cyberhuginn.com](https://cyberhuginn.com)  
**Contact:** contact@cyberhuginn.com

## Installation

```bash
pip install peyknotif
```

## Quick start

Create an app and a **secret** key (`sk_live_…`) in the Peyk console. Keep it on the server and never ship it in a mobile app or website.

```bash
export PEYK_URL="https://api.peyknotif.ir"
export PEYK_SK="sk_live_..."
```

```python
from peyknotif import PeykClient

client = PeykClient()          # reads PEYK_URL and PEYK_SK

result = client.send_to_user(
    "user-42",
    title="Your order has shipped 📦",
    body="Delivery tomorrow",
    url="myapp://orders/1001",
    data={"order_id": 1001},
    idempotency_key="order-1001-shipped",
)
print(result.id, result.status)           # msg_… queued

status = client.wait_for_message(result.id)   # optional: poll until completed/failed
print(status.sent, status.failed)
```

Explicit configuration: `PeykClient("sk_live_...", "https://api.peyknotif.ir", timeout=10, max_retries=3)`.

## Sending

| Method | Targets |
|---|---|
| `send_to_user(user_ids, **fields)` | every device registered with that `user_id` (string or list) |
| `send_to_device(device_ids, **fields)` | specific devices |
| `send_to_topic(topics, **fields)` | every device subscribed to the topic(s) |
| `send_to_tokens([{"platform": "android", "token": "..."}], **fields)` | raw tokens, no registration needed |
| `send_to_all(**fields)` | every device of the app |
| `send(targets, notification, send_at=None, idempotency_key=None)` | any combination of the above |

`**fields` are the notification fields (`title`, `body`, `image`, `url`, `data`, `priority`, `ttl`, `tag`, `actions`, `silent`, …) plus the optional `send_at` and `idempotency_key`. You can also pass a typed object:

```python
from datetime import datetime, timedelta, timezone
from peyknotif import Notification

client.send(
    {"topics": ["promo"]},
    Notification(
        title="Black Friday", body="Up to 50% off", image="https://cdn.example.com/bf.jpg",
        priority="high", ttl=86400, tag="promo-bf",
        actions=[{"id": "shop", "title": "Shop"}],
        android={"notification": {"ticker": "Black Friday!"}},   # native-payload escape hatches: android / ios / web
    ),
    send_at=datetime.now(timezone.utc) + timedelta(hours=2),    # naive datetimes are treated as UTC
)
```

Silent data-only message: `client.send_to_all(silent=True, data={"action": "sync_catalog"})`.

The request is validated before it is sent, using the same rules as the API (unknown fields, `https` images, `#RRGGBB` colors, `ttl` ≤ 28 days, at most 4 actions, at most 1,000 explicit targets). Pass `validate=False` to the client to skip this and let the server decide.

## Status and balance

```python
client.get_message("msg_...")   # MessageStatus(status, total, sent, failed, pending); messages are kept ~7 days
client.balance()                # remaining credits (int)
```

## Devices (public or secret key)

Use a **public** key (`pk_live_…`) for code that runs on user devices:

```python
app = PeykClient("pk_live_...", "https://api.peyknotif.ir")
device_id = app.register_device("android", fcm_token, user_id="user-42", topics=["news"])
app.subscribe(device_id, "promo")
app.unsubscribe(device_id, "promo")
app.delete_device(device_id)    # e.g. on logout
```

`platform` is `android`, `ios`, `web` (or `fcm`, `apns`, `webpush`). Registering the same token again is safe and returns the same `device_id`. A public key calling a server-only method (`send*`, `get_message`, `balance`) fails locally with `PeykValidationError`.

## Retries and idempotency

- Every `send` carries an `Idempotency-Key`; if you do not pass one, a random one is generated. Retrying a request can therefore never deliver the message twice. If the API reports the key as already used, `result.duplicate` is `True` and the original message id is returned.
- `429` (honouring `Retry-After`), `5xx` and network errors are retried up to `max_retries` times with 1 s, 2 s, 4 s backoff. Other `4xx` errors are raised immediately.
- Pass your own `idempotency_key` when you want a business-level guarantee (for example `order-1001-shipped`).

## Errors

All errors derive from `PeykError` (`.status`, `.code`, `.message`, `.retry_after`):

| Exception | HTTP | Typical `code` |
|---|---|---|
| `PeykValidationError` (also a `ValueError`) | local | – |
| `InvalidRequestError` | 400 | `invalid_notification`, `no_targets`, `too_many_targets`, `invalid_send_at` |
| `AuthenticationError` | 401 | `unauthorized` |
| `InsufficientCreditsError` | 402 | `insufficient_credits` |
| `ForbiddenError` | 403 | `forbidden_key_scope`, `app_suspended` |
| `NotFoundError` | 404 | `not_found` |
| `RateLimitError` | 429 | `rate_limited` |
| `ServerError` | 5xx | `unavailable` |
| `PeykConnectionError` | – | network failure or timeout after retries |

```python
from peyknotif import InsufficientCreditsError, PeykError

try:
    client.send_to_user("42", title="Hi")
except InsufficientCreditsError:
    ...   # top up credits in the console
except PeykError as exc:
    log.error("peyk failed: %s", exc)
```

## Async

`AsyncPeykClient` has the same methods and runs them in worker threads, so it works in FastAPI or aiohttp without extra dependencies:

```python
from peyknotif import AsyncPeykClient

async with AsyncPeykClient() as client:
    await client.send_to_user("42", title="Hello")
```

## Notes

- Delivery is billed per notification handed to FCM, APNs or Web Push; failed deliveries are refunded automatically.
- Use `topics` or `all=True` for large audiences; explicit targets are limited to 1,000 per request.
- The key is sent only in the `Authorization` header and is never included in `repr()` or error messages. Use an `https://` URL; the SDK warns otherwise.

## License

MIT
