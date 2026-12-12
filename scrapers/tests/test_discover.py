from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import yaml

from scrapers.discover import (
    discover_county,
    inspect_page_content,
    is_official_domain,
    normalize_state,
    write_draft_yaml,
)
from scrapers.search import SearchProvider

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_is_official_domain() -> None:
    assert is_official_domain("https://tax.traviscountytx.gov/delinquent.csv")
    assert is_official_domain("https://portal.txcourts.us/odyssey")
    assert is_official_domain("https://odyssey.tylerhost.net/Portal")
    assert is_official_domain("https://data.arcgis.com/datasets/parcels")
    assert not is_official_domain("https://random-lead-broker.com/list")


def test_inspect_tyler_portal_html() -> None:
    html = (FIXTURES_DIR / "sample_tyler_portal.html").read_text(encoding="utf-8")
    candidate = inspect_page_content(
        "https://odyssey.traviscountytx.gov/Portal",
        html,
        data_type="probate",
    )
    assert candidate.title == "Travis County Odyssey Probate Portal"
    assert candidate.platform_guess == "tyler_odyssey"
    assert candidate.requires_login is True
    assert candidate.has_captcha is False
    assert candidate.robots_allowed is True


def test_inspect_blocked_terms_and_captcha_html() -> None:
    html = (FIXTURES_DIR / "sample_blocked_terms.html").read_text(encoding="utf-8")
    candidate = inspect_page_content(
        "https://tax.examplecounty.gov/delinquent",
        html,
        data_type="tax_delinquent",
        robots_allowed=False,
    )
    assert candidate.file_type == "html_table"
    assert candidate.has_captcha is True
    assert candidate.robots_allowed is False
    assert candidate.confidence == "low"
    assert any("robots.txt" in f for f in candidate.flags)
    assert any("CAPTCHA" in f for f in candidate.flags)
    assert any("Terms/automated-access" in f for f in candidate.flags)


def test_write_draft_yaml_never_activates(tmp_path: Path) -> None:
    html = (FIXTURES_DIR / "sample_tyler_portal.html").read_text(encoding="utf-8")
    candidate = inspect_page_content(
        "https://odyssey.traviscountytx.gov/Portal",
        html,
        data_type="probate",
    )
    out = write_draft_yaml("Travis", "TX", [candidate], drafts_dir=tmp_path)
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    assert "TODO:" in content
    parsed = yaml.safe_load(content)
    assert parsed["active"] is False
    assert parsed["name"] == "Travis"
    assert parsed["state"] == "TX"
    assert len(parsed["discovered_candidates"]) == 1


class _FakeSearchProvider(SearchProvider):
    def __init__(self, urls: list[str]) -> None:
        self.urls = urls
        self.queries: list[str] = []

    def search(self, query: str, max_results: int = 8) -> list[str]:
        self.queries.append(query)
        return self.urls


def test_normalize_state() -> None:
    assert normalize_state("California") == "CA"
    assert normalize_state("ca") == "CA"
    assert normalize_state("  Texas ") == "TX"


def test_discover_with_fake_provider_filters_official_domains(tmp_path: Path) -> None:
    fake = _FakeSearchProvider(
        [
            "https://tax.riverside.gov/delinquent.csv",
            "https://spam-leads.com/riverside",
        ]
    )
    html = (FIXTURES_DIR / "sample_tyler_portal.html").read_text(encoding="utf-8")
    fake_candidate = inspect_page_content(
        "https://tax.riverside.gov/delinquent.csv",
        html,
        data_type="tax_delinquent",
    )
    with patch("scrapers.discover.inspect_url", return_value=fake_candidate) as mock_inspect:
        result = discover_county(
            "Riverside", "California", provider=fake, cache_dir=tmp_path
        )

    assert len(fake.queries) == 4
    assert result.queries_used == 4
    assert all("CA" in q for q in fake.queries)
    assert len(result.candidates) == 1
    assert any(
        item["url"] == "https://spam-leads.com/riverside"
        for item in result.needs_manual_review
    )
    mock_inspect.assert_called_once_with(
        "https://tax.riverside.gov/delinquent.csv", data_type="tax_delinquent"
    )

    # Second run without --refresh should hit cache (0 new queries)
    with patch("scrapers.discover.inspect_url", return_value=fake_candidate):
        cached_result = discover_county(
            "Riverside", "California", provider=fake, cache_dir=tmp_path
        )
    assert cached_result.queries_used == 0

    # With refresh=True, should re-query
    with patch("scrapers.discover.inspect_url", return_value=fake_candidate):
        refreshed_result = discover_county(
            "Riverside", "California", provider=fake, cache_dir=tmp_path, refresh=True
        )
    assert refreshed_result.queries_used == 4


def test_discover_seed_urls_mode() -> None:
    html = (FIXTURES_DIR / "sample_tyler_portal.html").read_text(encoding="utf-8")
    fake_candidate = inspect_page_content(
        "https://odyssey.riverside.courts.ca.gov/Portal",
        html,
        data_type="custom",
    )
    with patch("scrapers.discover.inspect_url", return_value=fake_candidate) as mock_inspect:
        result = discover_county(
            "Riverside",
            "CA",
            seed_urls=[
                "# comment line",
                "",
                "https://odyssey.riverside.courts.ca.gov/Portal",
            ],
        )

    assert len(result.candidates) == 1
    assert result.queries_used == 0
    mock_inspect.assert_called_once_with(
        "https://odyssey.riverside.courts.ca.gov/Portal", data_type="custom"
    )


def test_write_draft_yaml_zero_candidates(tmp_path: Path) -> None:
    out = write_draft_yaml("Riverside", "California", [], drafts_dir=tmp_path)
    parsed = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert parsed["state"] == "CA"
    assert parsed["active"] is False
    assert parsed["base_url"] == "TODO_FILL_BASE_URL"
    assert "Manually search for" in parsed["notes"]
