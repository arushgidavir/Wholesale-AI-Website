from __future__ import annotations

from unittest.mock import patch

from scrapers.cli import cmd_run_county
from scrapers.models import CountyConfig, DistressRecord, ScrapeResult


def test_dry_run_prints_counts_only(capsys) -> None:
    cfg = CountyConfig(
        name="Sonoma",
        state="CA",
        fips_code="06097",
        platform="socrata",
        base_url="https://data.example.gov/resource/abcd-1234.json",
    )
    record = DistressRecord(
        source_county="Sonoma, CA",
        record_type="tax_delinquent",
        case_or_parcel_number="123456789000",
        owner_name="SECRET OWNER",
        address="SECRET ADDRESS",
        filing_date=None,
        amount=100.0,
        source_url="https://data.example.gov/resource/abcd-1234.json",
    )
    result = ScrapeResult(
        county="Sonoma",
        status="success",
        records=[record],
        skipped_count=3,
        duplicate_count=2,
    )

    with (
        patch("scrapers.cli.find_county", return_value=cfg),
        patch("scrapers.cli.run_county", return_value=result),
    ):
        exit_code = cmd_run_county("Sonoma", dry_run=True)

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "records=1" in output
    assert "skipped=3" in output
    assert "duplicates=2" in output
    assert "SECRET OWNER" not in output
    assert "SECRET ADDRESS" not in output
