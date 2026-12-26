"""Common transport boundary for external APIs."""

import hashlib
import time
from typing import Any

import httpx


class ProviderError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def key(namespace: str, data: object) -> str:
    return namespace + ":" + hashlib.sha256(repr(data).encode()).hexdigest()


def get_json(client: httpx.Client, url: str, params: dict, retries: int = 0) -> Any:
    for attempt in range(retries + 1):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {429, 500, 502, 503, 504}:
                raise ProviderError("Provider rejected the request.") from exc
        except httpx.RequestError:
            pass
        except ValueError as exc:
            raise ProviderError("Provider returned invalid JSON.") from exc
        if attempt < retries:
            time.sleep(0.4 * 2**attempt)
    raise ProviderError("Provider temporarily unavailable.", 503)


INVALID_DATA = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
)
