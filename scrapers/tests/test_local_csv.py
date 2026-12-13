from __future__ import annotations

from pathlib import Path

from scrapers.models import CountyConfig
from scrapers.normalize import normalize_parcel_number
from scrapers.parcels.importer import iter_local_csv_parcels, map_parcel_row
from scrapers.platforms.local_csv import (
    LocalCsvScraper,
    mask_address,
    mask_owner_name,
)


def test_normalize_parcel_number_preserves_leading_zeros() -> None:
    assert normalize_parcel_number("012-345-678") == "012345678"
    assert normalize_parcel_number(" 012 345 678 ") == "012345678"
    assert normalize_parcel_number("012345678") == "012345678"


def test_mask_owner_name() -> None:
    assert mask_owner_name("ALICE TESTER") == "A*** T***"
    assert mask_owner_name("") == "(none)"


def test_mask_address_keeps_number_and_suffix() -> None:
    assert mask_address("123 MAIN ST") == "123 M*** ST"
    assert mask_address("") == "(none)"


def test_local_csv_delinquent_aggregation_and_missing_file(tmp_path: Path) -> None:
    csv_path = tmp_path / "fake_delinquent.csv"
    csv_path.write_text(
        "Pin,MailName,MailAddress,LegalParty1,RedemptionAmount,PowerOfSaleDate,TaxYear,BillStatus\n"
        "001-234-567,TESTER A,100 FAKE ST,TESTER ALICE,1000.00,2024-07-01,2022,Delinquent\n"
        "001-234-567,TESTER A,100 FAKE ST,TESTER ALICE,500.50,,2023,Delinquent\n"
        ",MISSING PIN,200 FAKE ST,NO PIN,100.00,,2023,Delinquent\n",
        encoding="utf-8",
    )

    cfg = CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="local_csv",
        base_url="",
        data_types=["tax_delinquent"],
        raw={
            "file_path": str(csv_path),
            "aggregate_by_parcel": True,
            "field_map": {
                "parcel_number": "Pin",
                "mail_name": "MailName",
                "address": "MailAddress",
                "owner_name": "LegalParty1",
                "amount": "RedemptionAmount",
                "power_of_sale_date": "PowerOfSaleDate",
                "tax_year": "TaxYear",
            },
        },
    )

    result = LocalCsvScraper(cfg).run()
    assert result.status == "success"
    assert result.skipped_count == 1
    assert len(result.records) == 1
    rec = result.records[0]
    assert rec.case_or_parcel_number == "001234567"
    assert rec.amount == 1500.50
    assert rec.filing_date == "2024-07-01"
    assert rec.status == "delinquent_2_years"
    assert rec.raw["oldest_tax_year"] == 2022
    assert rec.raw["delinquent_years_count"] == 2

    # Missing file -> failed with clear message
    missing_cfg = CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="local_csv",
        base_url="",
        raw={"file_path": str(tmp_path / "does_not_exist.csv")},
    )
    missing_res = LocalCsvScraper(missing_cfg).run()
    assert missing_res.status == "failed"
    assert "not found" in (missing_res.error or "").lower()


def test_local_csv_parcels_situs_and_legal_parties(tmp_path: Path) -> None:
    csv_path = tmp_path / "fake_roll.csv"
    csv_path.write_text(
        "PIN,LegalParty1,LegalParty2,MailName,MailAddress,SitusStreetNumber,SitusStreetName,SitusStreetType,SitusUnitNumber,SitusCityName,SitusZipCode,Land,Improvements\n"
        "001234567,FAKE OWNER ONE,FAKE OWNER TWO,MAILER,999 PO BOX,100,NORTH MAIN,STREET,4B,RIVERSIDE,92501,100000,150000\n",
        encoding="utf-8",
    )

    cfg = CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="local_csv",
        base_url="",
    )
    field_map = {
        "parcel_number": "PIN",
        "legal_party_1": "LegalParty1",
        "legal_party_2": "LegalParty2",
        "mail_name": "MailName",
        "mailing_address": "MailAddress",
        "situs_street_number": "SitusStreetNumber",
        "situs_street_name": "SitusStreetName",
        "situs_street_type": "SitusStreetType",
        "situs_unit_number": "SitusUnitNumber",
        "city": "SitusCityName",
        "zip": "SitusZipCode",
        "land_value": "Land",
        "improvements_value": "Improvements",
    }

    rows = list(iter_local_csv_parcels(str(csv_path)))
    assert len(rows) == 1
    mapped = map_parcel_row(
        rows[0], config=cfg, field_map=field_map, source_url=f"local://{csv_path.name}"
    )
    assert mapped is not None
    assert mapped["parcel_number"] == "001234567"
    assert mapped["owner_name"] == "FAKE OWNER ONE; FAKE OWNER TWO"
    assert mapped["situs_address_normalized"] == "100 N MAIN ST"
    assert mapped["assessed_value"] == 250000.0
