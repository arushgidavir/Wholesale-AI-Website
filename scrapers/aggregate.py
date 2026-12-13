from __future__ import annotations

from collections import defaultdict
from typing import Any

from scrapers.models import DistressRecord
from scrapers.normalize import normalize_parcel_number
from scrapers.platforms.csv_download import _parse_amount, _parse_date


def aggregate_by_parcel(
    parsed_rows: list[dict[str, Any]],
    *,
    source_county: str,
    record_type: str,
    field_map: dict[str, str],
    source_url: str,
    detail_fields: list[str] | None = None,
) -> tuple[list[DistressRecord], int]:
    """Aggregate multi-year delinquent rows into one record per parcel.

    Returns (records, skipped_count). Rows without a usable parcel number are skipped.
    When ``detail_fields`` is provided, only those source fields are kept in each
    ``raw['years']`` entry; otherwise the full source row is retained.
    """

    def col(std: str) -> str:
        return field_map.get(std, std)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skipped_count = 0

    for row in parsed_rows:
        pin = normalize_parcel_number(row.get(col("parcel_number")))
        if not pin or set(pin) == {"0"}:
            skipped_count += 1
            continue
        grouped[pin].append(row)

    records: list[DistressRecord] = []

    for pin, rows in grouped.items():
        years: list[int] = []
        total_amount = 0.0
        has_amount = False
        power_of_sale_date: str | None = None
        latest_owner = ""
        latest_addr = ""

        for row in rows:
            yr_raw = str(row.get(col("tax_year")) or "").strip()
            if yr_raw.isdigit():
                years.append(int(yr_raw))
            amount = _parse_amount(row.get(col("amount")))
            if amount is not None:
                total_amount += amount
                has_amount = True
            sale_date = _parse_date(row.get(col("power_of_sale_date")))
            if sale_date and (power_of_sale_date is None or sale_date > power_of_sale_date):
                power_of_sale_date = sale_date
            owner_cand = str(
                row.get(col("owner_name")) or row.get(col("mail_name")) or ""
            ).strip()
            if owner_cand:
                latest_owner = owner_cand
            addr_cand = str(row.get(col("address")) or "").strip()
            if addr_cand:
                latest_addr = addr_cand

        distinct_years = sorted(set(years))
        yr_count = len(distinct_years) if distinct_years else len(rows)
        oldest_year = distinct_years[0] if distinct_years else None
        status = (
            f"delinquent_{yr_count}_year"
            if yr_count == 1
            else f"delinquent_{yr_count}_years"
        )

        if detail_fields is None:
            detail_rows = rows
        else:
            detail_rows = [
                {field: row.get(field) for field in detail_fields} for row in rows
            ]

        records.append(
            DistressRecord(
                source_county=source_county,
                record_type=record_type,
                case_or_parcel_number=pin,
                owner_name=latest_owner,
                address=latest_addr,
                filing_date=power_of_sale_date,
                amount=round(total_amount, 2) if has_amount else None,
                status=status,
                raw={
                    "oldest_tax_year": oldest_year,
                    "delinquent_years_count": yr_count,
                    "years": detail_rows,
                },
                source_url=source_url,
            )
        )

    return records, skipped_count
