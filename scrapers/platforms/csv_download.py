from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from scrapers.base import BaseScraper
from scrapers.http_utils import fetch_with_backoff
from scrapers.models import DistressRecord
from scrapers.registry import register_scraper

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d")


def _parse_amount(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().replace("$", "").replace(",", "")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_date(raw: str | None) -> str | None:
    """Safely parse common date strings into ISO YYYY-MM-DD, or return None."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


@register_scraper("csv_download")
class CsvDownloadScraper(BaseScraper):
    """Downloads a public CSV (e.g., delinquent-tax list) and normalizes rows."""

    def fetch(self) -> str:
        response = fetch_with_backoff(
            self.config.base_url,
            robots_override=self.config.robots_override,
        )
        return response.text

    def parse(self, raw_data: str) -> list[dict[str, Any]]:
        reader = csv.DictReader(io.StringIO(raw_data))
        return [dict(row) for row in reader]

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        records: list[DistressRecord] = []
        default_type = (
            self.config.data_types[0] if self.config.data_types else "tax_delinquent"
        )

        for row in parsed_rows:
            case_or_parcel = (
                row.get("parcel_number")
                or row.get("parcel_id")
                or row.get("case_number")
                or row.get("account_number")
                or ""
            ).strip()
            owner = (
                row.get("owner_name")
                or row.get("owner")
                or row.get("decedent_name")
                or ""
            ).strip()
            party_role = (row.get("party_role") or "owner").strip() or "owner"
            address = (
                row.get("property_address")
                or row.get("address")
                or row.get("situs_address")
                or ""
            ).strip()
            filing_date = _parse_date(
                row.get("filing_date") or row.get("delinquent_date")
            )
            amount = _parse_amount(
                row.get("amount_due") or row.get("amount") or row.get("balance")
            )
            status = (row.get("status") or "").strip() or None

            if not case_or_parcel and not address:
                continue

            records.append(
                DistressRecord(
                    source_county=f"{self.config.name}, {self.config.state}",
                    record_type=default_type,
                    case_or_parcel_number=case_or_parcel,
                    owner_name=owner,
                    party_role=party_role,
                    address=address,
                    filing_date=filing_date,
                    amount=amount,
                    status=status,
                    raw=dict(row),
                    source_url=self.config.base_url,
                )
            )
        return records
