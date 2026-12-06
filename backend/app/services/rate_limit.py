import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import OrderedDict, deque
from threading import Lock

from fastapi import HTTPException, Request

from app.core.config import get_settings

_IDENTITY_SALT = secrets.token_bytes(32)


class InMemoryRateLimiter:
    def __init__(self, max_buckets: int = 20_000):
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._max_buckets = max_buckets
        self._lock = Lock()

    def enforce(
        self,
        request: Request,
        scope: str,
        *,
        ip_limit: int,
        ip_window_seconds: int,
        identity: str | None = None,
        identity_limit: int | None = None,
        identity_window_seconds: int | None = None,
    ) -> None:
        keys = [(f"{scope}:ip:{_client_ip(request)}", ip_limit, ip_window_seconds)]
        if identity and identity_limit and identity_window_seconds:
            identity_hash = hmac.new(
                _IDENTITY_SALT,
                identity.strip().casefold().encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            keys.append((
                f"{scope}:identity:{identity_hash}",
                identity_limit,
                identity_window_seconds,
            ))

        now = time.monotonic()
        with self._lock:
            active: list[tuple[str, int, int, deque[float]]] = []
            for key, limit, window_seconds in keys:
                bucket = self._buckets.get(key)
                if bucket is None:
                    bucket = deque()
                while bucket and bucket[0] <= now - window_seconds:
                    bucket.popleft()
                if not bucket and key in self._buckets:
                    self._buckets.pop(key)
                if len(bucket) >= limit:
                    retry_after = max(1, int(bucket[0] + window_seconds - now + 0.999))
                    raise HTTPException(
                        status_code=429,
                        detail="Too many requests; try again later",
                        headers={"Retry-After": str(retry_after)},
                    )
                active.append((key, limit, window_seconds, bucket))

            for key, _, _, bucket in active:
                if key not in self._buckets:
                    while len(self._buckets) >= self._max_buckets:
                        self._buckets.popitem(last=False)
                    self._buckets[key] = bucket
                else:
                    self._buckets.move_to_end(key)
                bucket.append(now)


def _client_ip(request: Request) -> str:
    client_host = request.client.host if request.client else "unknown"
    if get_settings().app_env.lower() == "production":
        forwarded_for = request.headers.get("x-forwarded-for", "")
        candidate = forwarded_for.rsplit(",", 1)[-1].strip()
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return client_host
        return candidate
    return client_host


rate_limiter = InMemoryRateLimiter()
