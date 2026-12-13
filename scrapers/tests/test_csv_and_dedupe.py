from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from scrapers.models import CountyConfig, DistressRecord, ScrapeResult
from scrapers.pipeline import dedupe_records, run_county
from scrapers.platforms.csv_download import CsvDownloadScraper, _parse_date

FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "sample_delinquent_tax.csv"


def _sample_config(*, robots_override: bool = False) -> CountyConfig:
    return CountyConfig(
        name="Travis",
        state="TX",
        fips_code="48453",
        platform="csv_download",
        base_url="https://example.com/delinquent.csv",
        data_types=["tax_delinquent"],
        active=True,
        robots_override=robots_override,
    )


def test_csv_parse_and_normalize() -> None:
    scraper = CsvDownloadScraper(_sample_config())
    raw = FIXTURE_CSV.read_text(encoding="utf-8")
    parsed = scraper.parse(raw)
    records = scraper.normalize(parsed)

    # 4th row has neither parcel nor address, so it is skipped -> 3 records
    assert len(records) == 3
    first = records[0]
    assert first.source_county == "Travis, TX"
    assert first.record_type == "tax_delinquent"
    assert first.case_or_parcel_number == "123-456-789"
    assert first.owner_name == "John Doe"
    assert first.party_role == "owner"
    assert first.address == "101 Main St Austin TX 78701"
    assert first.filing_date == "2025-02-01"
    assert first.amount == 4250.50
    assert first.raw["parcel_number"] == "123-456-789"


def test_parse_date_safe() -> None:
    assert _parse_date("2025-02-01") == "2025-02-01"
    assert _parse_date("02/01/2025") == "2025-02-01"
    assert _parse_date("not-a-date") is None
    assert _parse_date("") is None


def test_dedupe_records_keeps_multiple_parties_on_same_case() -> None:
    r1 = DistressRecord(
        source_county="Travis, TX",
        record_type="probate",
        case_or_parcel_number="CASE-1",
        owner_name="Alice",
        party_role="decedent",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    r2 = DistressRecord(
        source_county="Travis, TX",
        record_type="probate",
        case_or_parcel_number="CASE-1",
        owner_name="Bob",
        party_role="personal_representative",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    assert len(dedupe_records([r1, r2])) == 2


def test_dedupe_case_and_whitespace_insensitive() -> None:
    r1 = DistressRecord(
        source_county="Travis, TX",
        record_type="tax_delinquent",
        case_or_parcel_number=" ABC-123 ",
        owner_name="Alice",
        party_role="owner",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    r2 = DistressRecord(
        source_county="travis, tx",
        record_type="TAX_DELINQUENT",
        case_or_parcel_number="abc-123",
        owner_name="alice",
        party_role="OWNER",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    assert len(dedupe_records([r1, r2])) == 1


def test_robots_disallow_skips_county() -> None:
    cfg = _sample_config(robots_override=False)
    with patch("scrapers.http_utils.check_robots_txt", return_value=False):
        result = CsvDownloadScraper(cfg).run()
    assert result.status == "skipped_robots"
    assert result.warnings


def test_zero_records_after_previous_run_marks_partial() -> None:
    cfg = _sample_config()
    empty_result = ScrapeResult(county="Travis", status="success", records=[])
    with (
        patch("scrapers.pipeline.get_scraper") as mock_get_scraper,
        patch("scrapers.pipeline.county_had_previous_records", return_value=True),
        patch("scrapers.pipeline.record_scrape_run") as mock_record_run,
    ):
        mock_get_scraper.return_value.run.return_value = empty_result
        result = run_county(cfg, dry_run=False)

    assert result.status == "partial"
    assert result.warnings
    mock_record_run.assert_called_once()
    assert mock_record_run.call_args.kwargs["status"] == "partial"


def test_partial_run_upserts_valid_records_without_deactivating() -> None:
    cfg = _sample_config()
    record = DistressRecord(
        source_county="Travis, TX",
        record_type="tax_delinquent",
        case_or_parcel_number="123-456-789",
        owner_name="John Doe",
        address="101 Main St",
        filing_date=None,
        amount=100.0,
        source_url="local://fake.pdf",
    )
    partial_result = ScrapeResult(
        county="Travis", status="partial", records=[record], warnings=["bad row"]
    )
    with (
        patch("scrapers.pipeline.get_scraper") as mock_get_scraper,
        patch("scrapers.pipeline.upsert_distress_records", return_value=1) as mock_upsert,
        patch("scrapers.pipeline.deactivate_missing_records") as mock_deactivate,
        patch("scrapers.pipeline.record_scrape_run"),
    ):
        mock_get_scraper.return_value.run.return_value = partial_result
        result = run_county(cfg, dry_run=False)

    assert result.status == "partial"
    mock_upsert.assert_called_once()
    mock_deactivate.assert_not_called()
    assert any("partial" in warning.lower() for warning in result.warnings)
