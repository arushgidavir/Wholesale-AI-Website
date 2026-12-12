from __future__ import annotations

from pathlib import Path

from scrapers.models import CountyConfig, DistressRecord
from scrapers.pipeline import dedupe_records
from scrapers.platforms.csv_download import CsvDownloadScraper

FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "sample_delinquent_tax.csv"


def _sample_config() -> CountyConfig:
    return CountyConfig(
        name="Travis",
        state="TX",
        fips_code="48453",
        platform="csv_download",
        base_url="https://example.com/delinquent.csv",
        data_types=["tax_delinquent"],
        active=True,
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
    assert first.address == "101 Main St Austin TX 78701"
    assert first.filing_date == "2025-02-01"
    assert first.amount == 4250.50


def test_dedupe_records() -> None:
    scraper = CsvDownloadScraper(_sample_config())
    raw = FIXTURE_CSV.read_text(encoding="utf-8")
    records = scraper.normalize(scraper.parse(raw))

    deduped = dedupe_records(records)
    assert len(deduped) == 2
    parcels = {r.case_or_parcel_number for r in deduped}
    assert parcels == {"123-456-789", "987-654-321"}


def test_dedupe_case_and_whitespace_insensitive() -> None:
    r1 = DistressRecord(
        source_county="Travis, TX",
        record_type="tax_delinquent",
        case_or_parcel_number=" ABC-123 ",
        owner_name="A",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    r2 = DistressRecord(
        source_county="travis, tx",
        record_type="TAX_DELINQUENT",
        case_or_parcel_number="abc-123",
        owner_name="A",
        address="1 St",
        filing_date=None,
        amount=None,
        source_url="https://example.com",
    )
    assert len(dedupe_records([r1, r2])) == 1
