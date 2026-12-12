from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

logger = logging.getLogger(__name__)

SESSIONS_DIR = Path(__file__).resolve().parent / ".sessions"

BLOCK_INDICATORS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "two-factor",
    "multi-factor",
    "mfa",
    "one-time passcode",
    "access denied",
)


class ManualAttentionRequired(Exception):
    """Raised when a site presents a CAPTCHA, MFA prompt, or access block."""


def get_credentials(prefix: str) -> tuple[str, str]:
    """Read <PREFIX>_USERNAME and <PREFIX>_PASSWORD from environment variables."""
    if not prefix:
        raise ValueError("credential_env_prefix is required when requires_login is True")
    user_var = f"{prefix.upper()}_USERNAME"
    pass_var = f"{prefix.upper()}_PASSWORD"
    username = os.environ.get(user_var)
    password = os.environ.get(pass_var)
    if not username or not password:
        raise EnvironmentError(
            f"Missing credentials in environment: {user_var} and/or {pass_var}"
        )
    return username, password


def session_state_path(county_slug: str) -> Path:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    return SESSIONS_DIR / f"{county_slug}.json"


def detect_block_or_mfa(page: Page) -> str | None:
    """Return a reason string if the page appears to have a CAPTCHA, MFA, or block."""
    try:
        content = page.content().lower()
    except Exception:
        return None
    for indicator in BLOCK_INDICATORS:
        if indicator in content:
            return f"Detected '{indicator}' on {page.url}"
    return None


def save_session_state(context: BrowserContext, county_slug: str) -> None:
    path = session_state_path(county_slug)
    context.storage_state(path=str(path))
    logger.info("Saved browser session state to %s", path.name)
