"""Shared HTTP behaviour for every API client (04 'General rules').

- 20 s timeouts; ``User-Agent: hq-growth/1.0`` on every request.
- Reads retry 3 times with backoff on 429, 5xx and network errors. Sends NEVER retry.
- Errors raise ``ApiError(service, status, body_excerpt)`` with no tokens in the message.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import httpx

USER_AGENT = "hq-growth/1.0"
TIMEOUT = httpx.Timeout(20.0, connect=20.0)
READ_RETRIES = 3


class ApiError(Exception):
    def __init__(self, service: str, status: int | None, body_excerpt: str = "", *, timeout: bool = False):
        self.service = service
        self.status = status
        self.body_excerpt = (body_excerpt or "")[:300]
        self.timeout = timeout
        super().__init__(f"{service} API error (status={status}){' timeout' if timeout else ''}: {self.body_excerpt}")


class SendTimeout(ApiError):
    """A send call timed out: the message may have been sent. Never retried."""


class HttpClient:
    service = "api"

    def __init__(self, base_url: str, *, headers: dict[str, str] | None = None, auth: Any = None,
                 transport: httpx.BaseTransport | None = None, min_interval_s: float = 0.0,
                 sleep: Callable[[float], None] = time.sleep):
        h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        h.update(headers or {})
        self._http = httpx.Client(base_url=base_url, headers=h, auth=auth, timeout=TIMEOUT, transport=transport)
        self._min_interval = min_interval_s
        self._last = 0.0
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self._min_interval:
            wait = self._last + self._min_interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()

    def read(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """A read: retried on 429/5xx/network errors. 404 is returned to the caller (not raised)."""
        delay = 1.0
        last_exc: Exception | None = None
        for attempt in range(READ_RETRIES + 1):
            self._throttle()
            try:
                r = self._http.request(method, path, **kw)
            except httpx.TimeoutException:
                last_exc = ApiError(self.service, None, "timeout", timeout=True)
            except httpx.TransportError as e:
                last_exc = ApiError(self.service, None, type(e).__name__)
            else:
                if r.status_code == 429 or r.status_code >= 500:
                    last_exc = ApiError(self.service, r.status_code, _excerpt(r))
                elif r.status_code >= 400 and r.status_code != 404:
                    raise ApiError(self.service, r.status_code, _excerpt(r))
                else:
                    return r
            if attempt < READ_RETRIES:
                self._sleep(delay)
                delay *= 2
        assert last_exc is not None
        raise last_exc

    def send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """A send: exactly one attempt. A timeout raises SendTimeout ('may have been sent')."""
        self._throttle()
        try:
            r = self._http.request(method, path, **kw)
        except httpx.TimeoutException:
            raise SendTimeout(self.service, None, "timeout (may have been sent)", timeout=True) from None
        except httpx.TransportError as e:
            raise ApiError(self.service, None, type(e).__name__) from None
        if r.status_code >= 400:
            raise ApiError(self.service, r.status_code, _excerpt(r))
        return r

    def write(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """A non-send write (upsert, tag, delete lead): one attempt, errors raised."""
        return self.send(method, path, **kw)


def _excerpt(r: httpx.Response) -> str:
    try:
        return r.text[:300]
    except Exception:  # pragma: no cover
        return ""


def json_or_empty(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return {}
