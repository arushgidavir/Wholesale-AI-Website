from __future__ import annotations

from pathlib import Path

import yaml

from scrapers.discover import (
    inspect_page_content,
    is_official_domain,
    write_draft_yaml,
)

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
