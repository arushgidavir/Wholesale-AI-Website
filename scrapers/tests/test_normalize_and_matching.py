from __future__ import annotations

from unittest.mock import patch

from scrapers.matching import (
    count_needs_owner,
    generate_match_report,
    match_record_to_parcels,
)
from scrapers.models import CountyConfig
from scrapers.normalize import normalize_address, normalize_owner_name
from scrapers.parcels.importer import map_parcel_row


def test_normalize_address_with_units_and_suffixes() -> None:
    res = normalize_address("123 North Main Street, Apt 4B")
    assert res.normalized == "123 N MAIN ST"
    assert res.unit == "4B"

    res2 = normalize_address("4500 South Oak Boulevard #12")
    assert res2.normalized == "4500 S OAK BLVD"
    assert res2.unit == "12"


def test_normalize_owner_name_variants_llc_and_estate() -> None:
    # LAST, FIRST -> FIRST LAST + suffix stripped
    p1 = normalize_owner_name("DOE, JOHN A. JR.")
    assert p1.normalized == "JOHN A DOE"
    assert p1.is_entity is False
    assert p1.has_estate_indicator is False

    # LLC entity
    p2 = normalize_owner_name("ACME HOLDINGS, LLC")
    assert p2.normalized == "ACME HOLDINGS LLC"
    assert p2.is_entity is True
    assert p2.has_estate_indicator is False

    # Estate indicator
    p3 = normalize_owner_name("ESTATE OF JANE SMITH")
    assert p3.normalized == "ESTATE OF JANE SMITH"
    assert p3.is_entity is False
    assert p3.has_estate_indicator is True


def test_map_parcel_row_absentee_and_flags() -> None:
    cfg = CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="csv_download",
        base_url="https://example.com",
    )
    field_map = {
        "parcel_number": "APN",
        "situs_address": "SITUS",
        "mailing_address": "MAIL",
        "owner_name": "OWNER",
        "assessed_value": "VAL",
    }
    mapped = map_parcel_row(
        {
            "APN": "111-222-333",
            "SITUS": "100 North Main Street",
            "MAIL": "PO Box 99",
            "OWNER": "ACME PROPERTIES LLC",
            "VAL": "$250,000",
        },
        config=cfg,
        field_map=field_map,
        source_url="https://example.com/parcels.csv",
    )
    assert mapped is not None
    assert mapped["situs_address_normalized"] == "100 N MAIN ST"
    assert mapped["owner_is_entity"] is True
    assert mapped["is_absentee_owner"] is True
    assert mapped["assessed_value"] == 250000.0


def test_map_parcel_row_allows_missing_owner() -> None:
    cfg = CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="csv_download",
        base_url="https://example.com",
    )
    mapped = map_parcel_row(
        {"APN": "111-222-333", "SITUS": "100 North Main Street"},
        config=cfg,
        field_map={"parcel_number": "APN", "situs_address": "SITUS"},
        source_url="https://example.com/parcels.csv",
    )
    assert mapped is not None
    assert mapped["owner_name"] is None
    assert mapped["owner_name_normalized"] == ""


def test_matching_priority_and_probate_estate() -> None:
    parcels = [
        {
            "id": "p-1",
            "parcel_number": "111-222",
            "situs_address_normalized": "100 N MAIN ST",
            "mailing_address_normalized": "100 N MAIN ST",
            "owner_name_normalized": "ESTATE OF JANE DOE",
            "owner_has_estate_indicator": True,
        },
        {
            "id": "p-2",
            "parcel_number": "333-444",
            "situs_address_normalized": "200 OAK AVE",
            "mailing_address_normalized": "999 PINE RD",
            "owner_name_normalized": "BOB JONES",
            "owner_has_estate_indicator": False,
        },
        {
            "id": "p-3",
            "parcel_number": "555-666",
            "situs_address_normalized": "300 ELM ST",
            "mailing_address_normalized": "300 ELM ST",
            "owner_name_normalized": "BOB JONES",
            "owner_has_estate_indicator": False,
        },
    ]

    # 1. Exact parcel number -> 0.98 auto
    m1 = match_record_to_parcels(
        {"id": "r-1", "case_or_parcel_number": "111-222", "record_type": "tax_delinquent"},
        parcels,
    )
    assert len(m1) == 1
    assert m1[0].match_method == "parcel_number"
    assert m1[0].confidence == 0.98
    assert m1[0].status == "auto"

    # 2. Exact normalized address -> 0.90 auto
    m2 = match_record_to_parcels(
        {"id": "r-2", "address": "200 Oak Avenue", "record_type": "foreclosure"},
        parcels,
    )
    assert len(m2) == 1
    assert m2[0].match_method == "address"
    assert m2[0].confidence == 0.90
    assert m2[0].status == "auto"

    # 3. Probate decedent vs ESTATE OF JANE DOE -> estate_of
    m3 = match_record_to_parcels(
        {"id": "r-3", "owner_name": "DOE, JANE", "record_type": "probate"},
        parcels,
    )
    assert len(m3) == 1
    assert m3[0].match_method == "estate_of"
    assert m3[0].status == "needs_review"

    # 4. Duplicate owner -> multiple matches, all needs_review
    m4 = match_record_to_parcels(
        {"id": "r-4", "owner_name": "Bob Jones", "record_type": "probate"},
        parcels,
    )
    assert len(m4) == 2
    assert all(m.status == "needs_review" for m in m4)


def test_parcel_matching_normalizes_both_sides() -> None:
    parcels = [{"id": "p-1", "parcel_number": "060-650-001"}]
    matches = match_record_to_parcels(
        {
            "id": "r-1",
            "case_or_parcel_number": "060650001",
            "record_type": "tax_defaulted_power_to_sell",
        },
        parcels,
    )
    assert len(matches) == 1
    assert matches[0].match_method == "parcel_number"


def test_count_needs_owner_only_counts_addressed_leads() -> None:
    leads = [
        {"address": "1 MAIN ST", "owner_name": ""},
        {"address": "2 MAIN ST", "owner_name": None},
        {"address": "3 MAIN ST", "owner_name": "JANE DOE"},
        {"address": "", "owner_name": ""},
    ]
    assert count_needs_owner(leads) == 2


class _FakeResponse:
    def __init__(self, data: list[dict[str, object]]) -> None:
        self.data = data


class _FakeQuery:
    def __init__(self, data: list[dict[str, object]]) -> None:
        self._data = data

    def select(self, *args: object, **kwargs: object) -> "_FakeQuery":
        return self

    def order(self, *args: object, **kwargs: object) -> "_FakeQuery":
        return self

    def neq(self, *args: object, **kwargs: object) -> "_FakeQuery":
        return self

    def execute(self) -> _FakeResponse:
        return _FakeResponse(self._data)


class _FakeClient:
    def table(self, name: str) -> _FakeQuery:
        if name == "record_matches":
            return _FakeQuery(
                [
                    {
                        "id": "m-1",
                        "distress_record_id": "r-1",
                        "parcel_id": "p-1",
                        "match_method": "parcel_number",
                        "confidence": 0.98,
                        "status": "auto",
                    }
                ]
            )
        return _FakeQuery(
            [
                {"address": "1 MAIN ST", "owner_name": ""},
                {"address": "2 MAIN ST", "owner_name": None},
            ]
        )


def test_match_report_includes_needs_owner_count() -> None:
    with patch("scrapers.matching.get_supabase_client", return_value=_FakeClient()):
        report = generate_match_report()

    assert report["needs_owner"] == 2
    assert report["total"] == 1
