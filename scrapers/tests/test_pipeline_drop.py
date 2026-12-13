from __future__ import annotations

from unittest.mock import patch

from scrapers.models import CountyConfig, DistressRecord, ScrapeResult
from scrapers.pipeline import run_county


def _config() -> CountyConfig:
    return CountyConfig(
        name="Sonoma",
        state="CA",
        fips_code="06097",
        platform="socrata",
        base_url="https://data.example.gov/resource/abcd-1234.json",
        data_types=["tax_delinquent"],
        active=False,
    )


def _records(count: int) -> list[DistressRecord]:
    return [
        DistressRecord(
            source_county="Sonoma, CA",
            record_type="tax_delinquent",
            case_or_parcel_number=f"{i:012d}",
            owner_name="",
            address="1 FAKE ST",
            filing_date=None,
            amount=100.0,
            source_url="https://data.example.gov/resource/abcd-1234.json",
        )
        for i in range(count)
    ]


def test_drop_over_30_percent_marks_partial_and_skips_deactivation() -> None:
    cfg = _config()
    result = ScrapeResult(county="Sonoma", status="success", records=_records(69))
    with (
        patch("scrapers.pipeline.get_scraper") as mock_get_scraper,
        patch(
            "scrapers.pipeline.previous_successful_records_found", return_value=100
        ) as mock_previous,
        patch("scrapers.pipeline.upsert_distress_records", return_value=69) as mock_upsert,
        patch("scrapers.pipeline.deactivate_missing_records") as mock_deactivate,
        patch("scrapers.pipeline.record_scrape_run"),
    ):
        mock_get_scraper.return_value.run.return_value = result
        output = run_county(cfg, dry_run=False)

    assert output.status == "partial"
    assert any("dropped from 100 to 69" in warning for warning in output.warnings)
    assert any("Skipped deactivating" in warning for warning in output.warnings)
    mock_previous.assert_called_once_with("Sonoma")
    mock_upsert.assert_called_once()
    mock_deactivate.assert_not_called()


def test_drop_exactly_30_percent_stays_success_and_deactivates() -> None:
    cfg = _config()
    result = ScrapeResult(county="Sonoma", status="success", records=_records(70))
    with (
        patch("scrapers.pipeline.get_scraper") as mock_get_scraper,
        patch("scrapers.pipeline.previous_successful_records_found", return_value=100),
        patch("scrapers.pipeline.upsert_distress_records", return_value=70),
        patch("scrapers.pipeline.deactivate_missing_records") as mock_deactivate,
        patch("scrapers.pipeline.record_scrape_run"),
    ):
        mock_get_scraper.return_value.run.return_value = result
        output = run_county(cfg, dry_run=False)

    assert output.status == "success"
    assert not any("dropped from" in warning for warning in output.warnings)
    mock_deactivate.assert_called_once()


def test_dry_run_does_not_query_previous_count() -> None:
    cfg = _config()
    result = ScrapeResult(county="Sonoma", status="success", records=_records(10))
    with (
        patch("scrapers.pipeline.get_scraper") as mock_get_scraper,
        patch(
            "scrapers.pipeline.previous_successful_records_found"
        ) as mock_previous,
        patch("scrapers.pipeline.record_scrape_run") as mock_record_run,
    ):
        mock_get_scraper.return_value.run.return_value = result
        output = run_county(cfg, dry_run=True)

    assert output.status == "success"
    mock_previous.assert_not_called()
    mock_record_run.assert_not_called()
