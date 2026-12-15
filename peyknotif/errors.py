from __future__ import annotations


class PeykError(Exception):
    """Base class for every error raised by the SDK."""

    def __init__(self, message="", *, status=None, code=None, retry_after=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.retry_after = retry_after

    def __str__(self):
        parts = [p for p in (self.status, self.code) if p]
        prefix = f"[{' '.join(map(str, parts))}] " if parts else ""
        return prefix + str(self.message)


class PeykValidationError(PeykError, ValueError):
    """The request was rejected locally, before any HTTP call."""


class PeykConnectionError(PeykError):
    """Network failure or timeout (after retries)."""


class InvalidRequestError(PeykError):  # 400
    pass


class AuthenticationError(PeykError):  # 401 unauthorized
    pass


class InsufficientCreditsError(PeykError):  # 402
    pass


class ForbiddenError(PeykError):  # 403 (forbidden_key_scope, app_suspended)
    pass


class NotFoundError(PeykError):  # 404
    pass


class RateLimitError(PeykError):  # 429
    pass


class ServerError(PeykError):  # 5xx, incl. 503 unavailable
    pass


def error_for_status(status: int):
    if status == 400:
        return InvalidRequestError
    return {401: AuthenticationError, 402: InsufficientCreditsError, 403: ForbiddenError, 404: NotFoundError, 429: RateLimitError}.get(
        status, ServerError if status >= 500 else PeykError
    )
