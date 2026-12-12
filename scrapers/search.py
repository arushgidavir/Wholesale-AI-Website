from __future__ import annotations

import hashlib
import json
import os
import time
from abc import ABC, abstractmethod
from pathlib import Path

import httpx

from scrapers.http_utils import DEFAULT_USER_AGENT

SCRAPERS_ENV_PATH = Path(__file__).resolve().parent / ".env"
CACHE_DIR = Path(__file__).resolve().parent / ".cache"
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60


class SearchProviderError(Exception):
    """Raised when a search provider fails, is rate-limited, or is misconfigured."""


def load_scrapers_env(env_path: Path = SCRAPERS_ENV_PATH) -> None:
    """Load key=value pairs from scrapers/.env into os.environ without overwriting."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _cache_path(query: str, cache_dir: Path = CACHE_DIR) -> Path:
    digest = hashlib.sha256(query.encode("utf-8")).hexdigest()[:24]
    return cache_dir / f"{digest}.json"


def read_cached_search(
    query: str, *, cache_dir: Path = CACHE_DIR, ttl_seconds: int = CACHE_TTL_SECONDS
) -> list[str] | None:
    path = _cache_path(query, cache_dir)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - float(payload.get("cached_at", 0)) > ttl_seconds:
            return None
        return list(payload.get("urls", []))
    except Exception:
        return None


def write_cached_search(
    query: str, urls: list[str], *, cache_dir: Path = CACHE_DIR
) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(query, cache_dir)
    path.write_text(
        json.dumps({"cached_at": time.time(), "urls": urls}),
        encoding="utf-8",
    )


class SearchProvider(ABC):
    """Pluggable search provider interface."""

    @abstractmethod
    def search(self, query: str, max_results: int = 8) -> list[str]:
        """Return a list of result URLs for the given query."""


class BraveSearchProvider(SearchProvider):
    """Official Brave Search API provider (reads SEARCH_API_KEY from scrapers/.env or env)."""

    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str | None = None) -> None:
        load_scrapers_env()
        self.api_key = api_key or os.environ.get("SEARCH_API_KEY")
        if not self.api_key:
            raise SearchProviderError(
                "Missing SEARCH_API_KEY. Set SEARCH_API_KEY in scrapers/.env or your environment, "
                "or pass --urls <file> to inspect URLs manually."
            )

    def search(self, query: str, max_results: int = 8) -> list[str]:
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self.api_key,
            "User-Agent": DEFAULT_USER_AGENT,
        }
        resp: httpx.Response | None = None
        for attempt in range(2):
            try:
                resp = httpx.get(
                    self.ENDPOINT,
                    params={"q": query, "count": max_results},
                    headers=headers,
                    timeout=15.0,
                )
            except httpx.HTTPError as exc:
                raise SearchProviderError(
                    f"Brave Search request failed: {type(exc).__name__}"
                ) from None

            if resp.status_code == 429 and attempt == 0:
                time.sleep(2.0)
                continue
            break

        assert resp is not None
        if resp.status_code == 429:
            raise SearchProviderError(
                "Brave Search API rate limit / quota exceeded (HTTP 429). Stopping."
            )
        if resp.status_code in (401, 403):
            raise SearchProviderError(
                f"Brave Search API authentication failed (HTTP {resp.status_code}). "
                "Check SEARCH_API_KEY in scrapers/.env."
            )
        if resp.status_code >= 400:
            raise SearchProviderError(
                f"Brave Search API returned HTTP {resp.status_code}."
            )

        data = resp.json()
        results = data.get("web", {}).get("results", [])
        return [item["url"] for item in results if item.get("url")]
