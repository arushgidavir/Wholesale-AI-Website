from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from scrapers.models import CountyConfig
from scrapers.platforms.socrata import SocrataScraper

SONOMA_CONFIG = Path(__file__).resolve().parent.parent / "counties" / "sonoma_ca.yaml"


def _socrata_config(*, page_size: int = 2) -> CountyConfig:
    return CountyConfig(
        name="Sonoma",
        state="CA",
        fips_code="06097",
        platform="socrata",
        base_url="https://data.example.gov/resource/abcd-1234.json",
        data_types=["tax_delinquent"],
        active=False,
        raw={
            "dataset_id": "abcd-1234",
            "metadata_url": "https://data.example.gov/api/views/abcd-1234.json",
            "page_size": page_size,
            "where": "redeemed_date IS NULL",
            "select_fields": ["assessment_number", "taxyear", "defaultamt"],
            "address_fields": ["location_address", "location_city_state"],
            "field_map": {
                "parcel_number": "assessment_number",
                "tax_year": "taxyear",
                "amount": "defaultamt",
                "power_of_sale_date": "salenoticedate",
                "address": "location_address",
            },
            "detail_fields": [
                "taxyear",
                "default_date",
                "defaultamt",
                "salenoticedate",
            ],
        },
    )


def test_sonoma_config_is_official_socrata_and_inactive() -> None:
    config = CountyConfig.from_yaml(SONOMA_CONFIG)
    assert config.name == "Sonoma"
    assert config.state == "CA"
    assert config.fips_code == "06097"
    assert config.platform == "socrata"
    assert config.active is False
    assert config.base_url == (
        "https://data.sonomacounty.ca.gov/resource/bp8v-uax7.json"
    )
    assert config.raw["dataset_id"] == "bp8v-uax7"
    assert config.raw["field_map"]["parcel_number"] == "assessment_number"
    assert config.raw["where"] == "redeemed_date IS NULL"
    assert all(
        "mailaddress" not in str(field).lower()
        for field in config.raw["select_fields"]
    )


def test_socrata_aggregates_multiple_years_and_drops_mail_address() -> None:
    scraper = SocrataScraper(_socrata_config())
    rows = [
        {
            "assessment_number": "123-456-789-000",
            "taxyear": "2022",
            "defaultamt": 100.25,
            "default_date": "06/30/2022",
            "salenoticedate": "07/08/2024",
            "location_address": "1 FAKE ST",
            "location_city_state": "FAKE CITY CA",
            "mailaddress1": "SECRET MAILING",
        },
        {
            "assessment_number": "123456789000",
            "taxyear": "2023",
            "defaultamt": 50,
            "default_date": "06/30/2023",
            "salenoticedate": "08/06/2025",
            "location_address": "1 FAKE ST",
            "location_city_state": "FAKE CITY CA",
            "mailaddress1": "SECRET MAILING",
        },
        {
            "assessment_number": "0",
            "taxyear": "2023",
            "defaultamt": "1",
        },
        {
            "taxyear": "2023",
            "defaultamt": "2",
        },
    ]

    records = scraper.normalize(rows)

    assert len(records) == 1
    assert scraper._skipped_count == 2
    record = records[0]
    assert record.case_or_parcel_number == "123456789000"
    assert record.owner_name == ""
    assert record.address == "1 FAKE ST, FAKE CITY CA"
    assert record.amount == 150.25
    assert record.filing_date == "2025-08-06"
    assert record.status == "delinquent_2_years"
    assert record.raw["oldest_tax_year"] == 2022
    assert record.raw["delinquent_years_count"] == 2
    assert len(record.raw["years"]) == 2
    assert "mailaddress1" not in record.raw["years"][0]
    assert "SECRET MAILING" not in str(record.raw)


def test_socrata_fetch_paginates_and_sets_file_hash(monkeypatch) -> None:
    scraper = SocrataScraper(_socrata_config(page_size=2))
    pages = [
        [{"assessment_number": "111"}, {"assessment_number": "222"}],
        [{"assessment_number": "333"}],
    ]
    urls: list[str] = []

    class FakeResponse:
        def __init__(self, payload) -> None:
            self.payload = payload

        def json(self):
            return self.payload

    def fake_fetch(url: str, **kwargs):
        urls.append(url)
        if "/api/views/" in url:
            return FakeResponse({"rowsUpdatedAt": 123456})
        return FakeResponse(pages.pop(0))

    monkeypatch.setattr("scrapers.platforms.socrata.fetch_with_backoff", fake_fetch)

    raw = scraper.fetch()

    assert len(raw["rows"]) == 3
    assert len(urls) == 3
    assert urls[0].endswith("/api/views/abcd-1234.json")
    assert "%24limit=2" in urls[1]
    assert "%24offset=0" in urls[1]
    assert "%24where=redeemed_date%20IS%20NULL" in urls[1]
    assert "%24offset=2" in urls[2]
    assert scraper._file_hash
    assert scraper._source_file == "abcd-1234"
