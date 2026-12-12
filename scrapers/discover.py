from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml

from scrapers.http_utils import DEFAULT_USER_AGENT, check_robots_txt
from scrapers.search import (
    CACHE_DIR,
    BraveSearchProvider,
    SearchProvider,
    read_cached_search,
    write_cached_search,
)

MAX_QUERIES_PER_DATA_TYPE = 2

logger = logging.getLogger(__name__)

DRAFTS_DIR = Path(__file__).resolve().parent / "counties" / "drafts"

STATE_ABBREVIATIONS: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME",
    "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}


def normalize_state(state: str) -> str:
    """Normalize a state name or 2-letter code to uppercase 2-letter abbreviation."""
    cleaned = state.strip()
    if len(cleaned) == 2 and cleaned.isalpha():
        return cleaned.upper()
    abbr = STATE_ABBREVIATIONS.get(cleaned.lower())
    if abbr:
        return abbr
    raise ValueError(f"Unrecognized US state: {state!r}")

OFFICIAL_TLD_SUFFIXES = (".gov", ".us")
KNOWN_PLATFORM_DOMAINS = (
    "tylerhost.net",
    "tylertech.cloud",
    "arcgis.com",
    "opendata.arcgis.com",
    "socrata.com",
)

SEARCH_QUERIES: list[tuple[str, str]] = [
    ("tax_delinquent", '"{county}" "{state}" delinquent tax list OR tax sale'),
    ("parcel_owner", '"{county}" "{state}" assessor parcel owner GIS open data'),
    ("probate", '"{county}" "{state}" probate case search clerk of court'),
    ("foreclosure", '"{county}" "{state}" foreclosure OR sheriff sale listings'),
]

CAPTCHA_SIGNATURES = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
)

TERMS_SIGNATURES = (
    "no automated access",
    "automated access is prohibited",
    "prohibit automated",
    "scraping is prohibited",
    "terms of use",
)

LOGIN_SIGNATURES = (
    "sign in",
    "log in",
    "login",
    "create an account",
    "register to access",
    'type="password"',
)


@dataclass
class DiscoveryCandidate:
    url: str
    title: str
    data_type: str
    file_type: str | None
    requires_login: bool
    platform_guess: str
    robots_allowed: bool
    has_captcha: bool
    flags: list[str] = field(default_factory=list)
    confidence: str = "low"

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "data_type": self.data_type,
            "file_type": self.file_type,
            "requires_login": self.requires_login,
            "platform_guess": self.platform_guess,
            "robots_allowed": self.robots_allowed,
            "has_captcha": self.has_captcha,
            "confidence": self.confidence,
            "flags": self.flags,
        }


def is_official_domain(url: str) -> bool:
    """Return True if the URL host looks like an official gov/state/county/court-platform domain."""
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if any(host.endswith(suffix) for suffix in OFFICIAL_TLD_SUFFIXES):
        return True
    if any(host == dom or host.endswith(f".{dom}") for dom in KNOWN_PLATFORM_DOMAINS):
        return True
    if "county" in host and host.endswith(".org"):
        return True
    return False


def guess_file_type(url: str, content_type: str = "", html: str = "") -> str | None:
    path = urlparse(url).path.lower()
    ct = content_type.lower()
    if path.endswith(".csv") or "text/csv" in ct:
        return "csv"
    if path.endswith(".xlsx") or path.endswith(".xls") or "spreadsheet" in ct:
        return "xlsx"
    if path.endswith(".pdf") or "application/pdf" in ct:
        return "pdf"
    if "<table" in html.lower():
        return "html_table"
    return None


def guess_platform(url: str, html: str, file_type: str | None) -> str:
    lower_url = url.lower()
    lower_html = html.lower()
    if "tyler" in lower_url or "odyssey" in lower_html or "tylerhost.net" in lower_url:
        return "tyler_odyssey"
    if "socrata" in lower_url or "socrata" in lower_html:
        return "socrata"
    if "arcgis" in lower_url or "hub.arcgis.com" in lower_html:
        return "arcgis_hub"
    if file_type == "csv":
        return "csv_download"
    if file_type == "pdf":
        return "pdf_list"
    return "custom"


def extract_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return re.sub(r"\s+", " ", unescape(match.group(1))).strip()


def inspect_page_content(
    url: str,
    html: str,
    *,
    data_type: str,
    content_type: str = "text/html",
    robots_allowed: bool = True,
) -> DiscoveryCandidate:
    """Inspect a fetched public page (read-only) and extract candidate metadata."""
    lower_html = html.lower()
    title = extract_title(html)
    file_type = guess_file_type(url, content_type, html)
    platform_guess = guess_platform(url, html, file_type)
    requires_login = any(sig in lower_html for sig in LOGIN_SIGNATURES)
    has_captcha = any(sig in lower_html for sig in CAPTCHA_SIGNATURES)

    flags: list[str] = []
    if not robots_allowed:
        flags.append("robots.txt disallows automated access")
    if has_captcha:
        flags.append("CAPTCHA detected")
    for sig in TERMS_SIGNATURES:
        if sig in lower_html:
            flags.append(f"Terms/automated-access notice detected ('{sig}')")
            break

    confidence = "high" if (robots_allowed and not has_captcha and (file_type or platform_guess != "custom")) else "medium"
    if not robots_allowed or has_captcha:
        confidence = "low"

    return DiscoveryCandidate(
        url=url,
        title=title,
        data_type=data_type,
        file_type=file_type,
        requires_login=requires_login,
        platform_guess=platform_guess,
        robots_allowed=robots_allowed,
        has_captcha=has_captcha,
        flags=flags,
        confidence=confidence,
    )


def search_duckduckgo(query: str, max_results: int = 8) -> list[str]:
    """Run a read-only DuckDuckGo HTML search and return result URLs."""
    try:
        resp = httpx.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"User-Agent": DEFAULT_USER_AGENT},
            timeout=15.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("Search failed for query %r: %s", query, exc)
        return []

    urls: list[str] = []
    for match in re.finditer(r'href="([^"]+)"', resp.text):
        href = unescape(match.group(1))
        if "uddg=" in href:
            parsed = urlparse(href)
            uddg = parse_qs(parsed.query).get("uddg")
            if uddg:
                href = unquote(uddg[0])
        if href.startswith("http") and "duckduckgo.com" not in href:
            if href not in urls:
                urls.append(href)
        if len(urls) >= max_results:
            break
    return urls


def inspect_url(url: str, *, data_type: str) -> DiscoveryCandidate | None:
    """Check robots.txt and read-only fetch a candidate URL."""
    robots_allowed = check_robots_txt(url)
    if not robots_allowed:
        return DiscoveryCandidate(
            url=url,
            title="(skipped: disallowed by robots.txt)",
            data_type=data_type,
            file_type=guess_file_type(url),
            requires_login=False,
            platform_guess=guess_platform(url, "", guess_file_type(url)),
            robots_allowed=False,
            has_captcha=False,
            flags=["robots.txt disallows automated access"],
            confidence="low",
        )

    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            timeout=15.0,
            follow_redirects=True,
        )
        content_type = resp.headers.get("content-type", "")
        text = resp.text if "text" in content_type or "html" in content_type or "csv" in content_type else ""
        return inspect_page_content(
            str(resp.url),
            text,
            data_type=data_type,
            content_type=content_type,
            robots_allowed=robots_allowed,
        )
    except Exception as exc:
        logger.debug("Could not inspect %s: %s", url, exc)
        return None


@dataclass
class DiscoveryResult:
    candidates: list[DiscoveryCandidate] = field(default_factory=list)
    needs_manual_review: list[dict[str, str]] = field(default_factory=list)
    queries_used: int = 0


def discover_county(
    county: str,
    state: str,
    *,
    provider: SearchProvider | None = None,
    seed_urls: list[str] | None = None,
    refresh: bool = False,
    cache_dir: Path = CACHE_DIR,
) -> DiscoveryResult:
    """Search for official county sources (or inspect seed_urls) across distressed-property types."""
    state_abbr = normalize_state(state)
    seen_urls: set[str] = set()
    candidates: list[DiscoveryCandidate] = []
    manual_review: list[dict[str, str]] = []
    queries_used = 0

    if seed_urls is not None:
        for raw_url in seed_urls:
            url = raw_url.strip()
            if not url or url.startswith("#") or url in seen_urls:
                continue
            seen_urls.add(url)
            candidate = inspect_url(url, data_type="custom")
            if candidate is not None:
                candidates.append(candidate)
        return DiscoveryResult(candidates=candidates, queries_used=0)

    active_provider = provider or BraveSearchProvider()
    per_type_counts: dict[str, int] = {}

    for data_type, template in SEARCH_QUERIES:
        if per_type_counts.get(data_type, 0) >= MAX_QUERIES_PER_DATA_TYPE:
            continue
        query = template.format(county=county, state=state_abbr)
        per_type_counts[data_type] = per_type_counts.get(data_type, 0) + 1

        cached = None if refresh else read_cached_search(query, cache_dir=cache_dir)
        if cached is not None:
            raw_urls = cached
        else:
            raw_urls = active_provider.search(query)
            queries_used += 1
            write_cached_search(query, raw_urls, cache_dir=cache_dir)

        for url in raw_urls:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            if not is_official_domain(url):
                if len(manual_review) < 5:
                    manual_review.append({"data_type": data_type, "url": url})
                continue
            candidate = inspect_url(url, data_type=data_type)
            if candidate is not None:
                candidates.append(candidate)

    return DiscoveryResult(
        candidates=candidates,
        needs_manual_review=manual_review,
        queries_used=queries_used,
    )


def write_draft_yaml(
    county: str,
    state: str,
    candidates: list[DiscoveryCandidate],
    *,
    needs_manual_review: list[dict[str, str]] | None = None,
    drafts_dir: Path = DRAFTS_DIR,
) -> Path:
    """Write a draft county YAML with active: false and TODOs for manual review."""
    state_abbr = normalize_state(state)
    drafts_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", f"{county}_{state_abbr}".lower()).strip("_")
    out_path = drafts_dir / f"{slug}.yaml"

    primary = candidates[0] if candidates else None
    if candidates:
        notes = (
            "DRAFT generated by `python -m scrapers discover`. "
            "Verify URL, platform, and terms before activating."
        )
    else:
        notes = (
            f"No official candidates found for {county}, {state_abbr}. "
            "Manually search for: (1) County Treasurer delinquent tax list, "
            "(2) County Assessor parcel/GIS open data, (3) Clerk of Court probate search, "
            "and (4) Sheriff/foreclosure sale listings, then re-run with --urls <file>."
        )

    draft_data: dict[str, Any] = {
        "name": county,
        "state": state_abbr,
        "fips_code": "TODO_FILL_FIPS",
        "platform": primary.platform_guess if primary else "TODO_CHOOSE_PLATFORM",
        "base_url": primary.url if primary else "TODO_FILL_BASE_URL",
        "requires_login": primary.requires_login if primary else False,
        "credential_env_prefix": "",
        "data_types": sorted({c.data_type for c in candidates}) or ["TODO_DATA_TYPES"],
        "schedule": "weekly",
        "active": False,
        "notes": notes,
        "discovered_candidates": [c.to_dict() for c in candidates],
        "needs_manual_review": needs_manual_review or [],
    }

    header = (
        "# DRAFT COUNTY CONFIG — DO NOT ACTIVATE WITHOUT MANUAL REVIEW\n"
        "# TODO: Verify fips_code, base_url, platform, and requires_login.\n"
        "# TODO: Review any flags (robots.txt, CAPTCHA, terms of use) below.\n"
        "# TODO: Move to scrapers/counties/ and set active: true when ready.\n\n"
    )
    out_path.write_text(
        header + yaml.safe_dump(draft_data, sort_keys=False),
        encoding="utf-8",
    )
    return out_path
