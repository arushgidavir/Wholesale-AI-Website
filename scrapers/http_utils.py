from __future__ import annotations

import logging
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "WholesaleDistressBot/0.1 (+https://github.com/local/wholesale-scrapers)"
)


class RobotsDisallowedError(Exception):
    """Raised when robots.txt disallows fetching and robots_override is False."""


def check_robots_txt(url: str, user_agent: str = DEFAULT_USER_AGENT) -> bool:
    """Return True if allowed by robots.txt; log a warning and return False if disallowed."""
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    try:
        resp = httpx.get(
            robots_url,
            headers={"User-Agent": user_agent},
            timeout=10.0,
            follow_redirects=True,
        )
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
            allowed = rp.can_fetch(user_agent, url)
            if not allowed:
                logger.warning("robots.txt disallows fetching %s", url)
            return allowed
    except Exception as exc:
        logger.debug("Could not fetch robots.txt at %s: %s", robots_url, exc)
    return True


def fetch_with_backoff(
    url: str,
    *,
    user_agent: str = DEFAULT_USER_AGENT,
    delay_seconds: float = 1.0,
    max_retries: int = 3,
    timeout: float = 30.0,
    robots_override: bool = False,
) -> httpx.Response:
    """Fetch a URL with robots.txt check, rate-limit delay, clear User-Agent, and backoff."""
    allowed = check_robots_txt(url, user_agent=user_agent)
    if not allowed:
        if not robots_override:
            raise RobotsDisallowedError(f"robots.txt disallows fetching {url}")
        logger.warning("robots_override=true: proceeding despite robots.txt disallow for %s", url)

    last_exc: Exception | None = None
    for attempt in range(max_retries):
        if attempt > 0:
            backoff = delay_seconds * (2 ** attempt)
            logger.info("Retrying %s in %.1fs (attempt %d/%d)", url, backoff, attempt + 1, max_retries)
            time.sleep(backoff)
        elif delay_seconds > 0:
            time.sleep(delay_seconds)

        try:
            resp = httpx.get(
                url,
                headers={"User-Agent": user_agent},
                timeout=timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_exc = exc
            logger.warning("Request failed for %s: %s", url, exc)

    raise RuntimeError(f"Failed to fetch {url} after {max_retries} attempts: {last_exc}")
