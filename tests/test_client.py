import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import fake_peyk
from peyknotif import (
    AsyncPeykClient, AuthenticationError, ForbiddenError, InsufficientCreditsError, InvalidRequestError,
    NotFoundError, Notification, PeykClient, PeykConnectionError, PeykValidationError, RateLimitError, ServerError,
)

SK, PK = "sk_live_" + "a" * 24, "pk_live_" + "b" * 24


def make(key=SK, **kw):
    server, state, url = fake_peyk.start()
    client = PeykClient(key, url, **kw)
    client._sleep = lambda s: state.requests.append(("SLEEP", s, {}, None))
    return client, state, server


def sleeps(state):
    return [r[1] for r in state.requests if r[0] == "SLEEP"]


def calls(state):
    return [r for r in state.requests if r[0] != "SLEEP"]


def test_send_request_shape_and_result():
    client, state, server = make()
    try:
        result = client.send_to_user("user-42", title="سفارش شما ارسال شد 📦", body="فردا", url="myapp://orders/1001",
                                     data={"order_id": 1001}, idempotency_key="order-1001-shipped")
        assert (result.id, result.status, result.duplicate) == ("msg_1", "queued", False)
        method, path, headers, body = calls(state)[0]
        assert (method, path) == ("POST", "/v1/send")
        assert headers["Authorization"] == "Bearer " + SK
        assert headers["Idempotency-Key"] == "order-1001-shipped"
        assert body == {"targets": {"user_ids": ["user-42"]},
                        "notification": {"title": "سفارش شما ارسال شد 📦", "body": "فردا", "url": "myapp://orders/1001", "data": {"order_id": 1001}}}
    finally:
        server.shutdown()


def test_duplicate_idempotency_key_is_reported():
    client, state, server = make()
    try:
        first = client.send_to_topic("news", title="x", idempotency_key="k1")
        again = client.send_to_topic("news", title="x", idempotency_key="k1")
        assert first.id == again.id and again.duplicate is True and first.duplicate is False
    finally:
        server.shutdown()


def test_random_idempotency_key_is_generated_per_call():
    client, state, server = make()
    try:
        client.send_to_all(title="a")
        client.send_to_all(title="a")
        keys = [c[2]["Idempotency-Key"] for c in calls(state)]
        assert len(set(keys)) == 2 and all(len(k) == 32 for k in keys)
    finally:
        server.shutdown()


def test_send_accepts_dataclass_dict_and_send_at():
    client, state, server = make()
    try:
        when = datetime(2026, 12, 20, 9, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        result = client.send({"topics": ["promo"]}, Notification(title="t", priority="high"), send_at=when)
        assert result.status == "scheduled"
        body = calls(state)[0][3]
        assert body["send_at"] == "2026-12-20T05:30:00Z" and body["notification"] == {"title": "t", "priority": "high"}
        client.send_to_all(title="naive", send_at=datetime(2026, 12, 20, 9, 0))
        assert calls(state)[1][3]["send_at"] == "2026-12-20T09:00:00Z"
    finally:
        server.shutdown()


def test_local_validation_happens_before_any_request():
    client, state, server = make()
    try:
        for call in (lambda: client.send_to_user("1", image="http://x/a.png", title="t"),
                     lambda: client.send_to_user("1"),
                     lambda: client.send_to_user("1", title="t", notification={"title": "t"}),
                     lambda: client.send_to_user("1", title="t", send_at="")):
            with pytest.raises(PeykValidationError):
                call()
        assert calls(state) == []
    finally:
        server.shutdown()


def test_public_key_cannot_use_server_endpoints_but_can_register_devices():
    client, state, server = make(PK)
    try:
        for call in (lambda: client.send_to_all(title="t"), lambda: client.balance(), lambda: client.get_message("msg_1")):
            with pytest.raises(PeykValidationError):
                call()
        assert calls(state) == []
        assert client.register_device("android", "tok", user_id="user-42", topics=["news"]) == "dev_9f2c"
        assert calls(state)[0][3] == {"platform": "android", "token": "tok", "user_id": "user-42", "topics": ["news"]}
    finally:
        server.shutdown()


def test_server_side_scope_error_maps_to_forbidden():
    client, state, server = make(PK)
    try:
        client._require_secret = lambda op: None  # bypass the local guard to test the server's answer
        with pytest.raises(ForbiddenError) as info:
            client.balance()
        assert info.value.code == "forbidden_key_scope" and info.value.status == 403
    finally:
        server.shutdown()


def test_error_mapping():
    client, state, server = make(max_retries=0)
    try:
        cases = [(400, "invalid_notification", InvalidRequestError), (401, "unauthorized", AuthenticationError),
                 (402, "insufficient_credits", InsufficientCreditsError), (403, "app_suspended", ForbiddenError),
                 (404, "not_found", NotFoundError), (429, "rate_limited", RateLimitError), (503, "unavailable", ServerError)]
        for status, code, cls in cases:
            state.queue.append((status, {}, {"error": {"code": code, "message": "msg " + code}}))
            with pytest.raises(cls) as info:
                client.balance()
            assert info.value.code == code and info.value.status == status and "msg " + code in str(info.value)
    finally:
        server.shutdown()


def test_retries_reuse_the_same_idempotency_key_with_backoff():
    client, state, server = make()
    try:
        err = {"error": {"code": "unavailable", "message": "try again"}}
        state.queue += [(503, {}, err), (503, {}, err)]
        result = client.send_to_all(title="t")
        assert result.id == "msg_1"
        sent = calls(state)
        assert len(sent) == 3 and len({c[2]["Idempotency-Key"] for c in sent}) == 1
        assert sleeps(state) == [1, 2]
    finally:
        server.shutdown()


def test_rate_limit_honours_retry_after():
    client, state, server = make()
    try:
        state.queue.append((429, {"Retry-After": "7"}, {"error": {"code": "rate_limited", "message": "slow down"}}))
        assert client.balance() == 12840
        assert sleeps(state) == [7.0]
    finally:
        server.shutdown()


def test_client_errors_are_not_retried_and_retries_are_bounded():
    client, state, server = make(max_retries=2)
    try:
        state.queue.append((400, {}, {"error": {"code": "no_targets", "message": "x"}}))
        with pytest.raises(InvalidRequestError):
            client.balance()
        assert len(calls(state)) == 1 and sleeps(state) == []
        state.requests.clear()
        state.queue += [(503, {}, {"error": {"code": "unavailable", "message": "x"}})] * 5
        with pytest.raises(ServerError):
            client.balance()
        assert len(calls(state)) == 3  # first try + 2 retries
    finally:
        server.shutdown()


def test_unreachable_server_raises_connection_error():
    client = PeykClient(SK, "http://127.0.0.1:9", timeout=0.5, max_retries=1)
    client._sleep = lambda s: None
    with pytest.raises(PeykConnectionError):
        client.balance()


def test_message_status_and_polling():
    client, state, server = make()
    try:
        status = client.wait_for_message("msg_1", interval=0.01)
        assert status.done and status.status == "completed" and (status.total, status.sent, status.pending) == (2, 2, 0)
        assert state.polls == 3 and len(sleeps(state)) == 2
    finally:
        server.shutdown()


def test_wait_for_message_times_out():
    client, state, server = make()
    try:
        with pytest.raises(TimeoutError):
            client.wait_for_message("msg_1", timeout=0.0, interval=1.0)
    finally:
        server.shutdown()


def test_device_lifecycle_and_path_quoting():
    client, state, server = make(PK)
    try:
        assert client.register_device("web", '{"endpoint": "https://push"}', device_id="my-dev") == "my-dev"
        client.subscribe("dev_1", "sale/black friday")
        client.unsubscribe("dev_1", "news")
        client.delete_device("dev_1")
        with pytest.raises(NotFoundError):
            client.delete_device("missing")
        paths = [(c[0], c[1]) for c in calls(state)]
        assert paths[1:] == [("POST", "/v1/devices/dev_1/topics/sale%2Fblack%20friday"), ("DELETE", "/v1/devices/dev_1/topics/news"),
                             ("DELETE", "/v1/devices/dev_1"), ("DELETE", "/v1/devices/missing")]
        with pytest.raises(PeykValidationError):
            client.register_device("symbian", "t")
    finally:
        server.shutdown()


def test_configuration_checks_and_secret_hygiene():
    import os
    saved = {k: os.environ.pop(k, None) for k in ("PEYK_URL", "PEYK_SK", "PEYK_PK")}
    try:
        with pytest.raises(PeykValidationError):
            PeykClient()
        with pytest.raises(PeykValidationError):
            PeykClient(SK)  # no base_url
        os.environ.update(PEYK_URL="https://peyk.example.com/", PEYK_SK=SK + "\n")
        client = PeykClient.from_env()
        assert client.base_url == "https://peyk.example.com" and client.api_key == SK
        assert SK not in repr(client)
    finally:
        for k in ("PEYK_URL", "PEYK_SK", "PEYK_PK"):
            os.environ.pop(k, None)
        os.environ.update({k: v for k, v in saved.items() if v is not None})


def test_async_client_has_the_same_methods():
    server, state, url = fake_peyk.start()

    async def run():
        async with AsyncPeykClient(SK, url) as client:
            result = await client.send_to_user("42", title="سلام", idempotency_key="a1")
            return result, await client.balance()

    try:
        result, credits = asyncio.run(run())
        assert result.id == "msg_1" and credits == 12840
    finally:
        server.shutdown()
