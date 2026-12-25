"""Async wrapper: runs the (thread-safe) sync client in worker threads, so it needs no extra dependency."""
from __future__ import annotations

import asyncio
import functools

from .client import PeykClient

_METHODS = (
    "send", "send_to_user", "send_to_device", "send_to_topic", "send_to_tokens", "send_to_all",
    "get_message", "wait_for_message", "balance",
    "register_device", "delete_device", "subscribe", "unsubscribe",
)


class AsyncPeykClient:
    """``await client.send_to_user("42", title="سلام")`` – same methods and arguments as ``PeykClient``."""

    def __init__(self, *args, **kwargs):
        self._client = PeykClient(*args, **kwargs)
        for name in _METHODS:
            setattr(self, name, self._wrap(getattr(self._client, name)))

    @staticmethod
    def _wrap(method):
        @functools.wraps(method)
        async def call(*args, **kwargs):
            return await asyncio.get_running_loop().run_in_executor(None, functools.partial(method, *args, **kwargs))

        return call

    async def aclose(self) -> None:
        await asyncio.get_running_loop().run_in_executor(None, self._client.close)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()

    def __repr__(self):
        return f"Async{self._client!r}"
