from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path

import httpx

from scrapers.http_utils import DEFAULT_USER_AGENT

SCRAPERS_ENV_PATH = Path(__file__).resolve().parent / ".env"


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
        try:
            resp = httpx.get(
                self.ENDPOINT,
                params={"q": query, "count": max_results},
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": self.api_key,
                    "User-Agent": DEFAULT_USER_AGENT,
                },
                timeout=15.0,
            )
        except httpx.HTTPError as exc:
            raise SearchProviderError(f"Brave Search request failed: {exc}") from exc

        if resp.status_code == 429:
            raise SearchProviderError(
                "Brave Search API rate limit exceeded (HTTP 429). Wait and retry later."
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
