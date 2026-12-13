from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import Any

from scrapers.aggregate import aggregate_by_parcel
from scrapers.base import BaseScraper
from scrapers.models import DistressRecord, ScrapeResult
from scrapers.normalize import normalize_parcel_number
from scrapers.platforms.csv_download import _parse_amount, _parse_date
from scrapers.registry import register_scraper


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file by streaming in 64KB chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def mask_owner_name(name: str) -> str:
    """Mask an owner name for safe CLI preview (e.g., 'JOHN DOE' -> 'J*** D***')."""
    if not name or not name.strip():
        return "(none)"
    parts = name.strip().split()
    masked = [f"{p[0]}***" if len(p) > 1 else "*" for p in parts]
    return " ".join(masked)


def mask_address(address: str) -> str:
    """Partly mask an address for safe CLI preview (e.g., '123 MAIN ST' -> '123 M*** ST')."""
    if not address or not address.strip():
        return "(none)"
    parts = address.strip().split()
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} ***"
    masked = [
        parts[0],
        *[f"{part[0]}***" if len(part) > 1 else "*" for part in parts[1:-1]],
        parts[-1],
    ]
    return " ".join(masked)


@register_scraper("local_csv")
class LocalCsvScraper(BaseScraper):
    """Reads a local CSV from scrapers/data/ (never committed) and aggregates/normalizes rows."""

    def _resolve_path(self) -> Path:
        raw_path = str(self.config.raw.get("file_path", "")).strip()
        if not raw_path:
            raise FileNotFoundError(
                f"County '{self.config.name}' has no file_path configured."
            )
        path = Path(raw_path)
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.exists():
            raise FileNotFoundError(
                f"Local CSV file not found for {self.config.name}: {path.name}"
            )
        if path.stat().st_size == 0:
            raise ValueError(
                f"Local CSV file is empty for {self.config.name}: {path.name}"
            )
        return path

    def fetch(self) -> Path:
        return self._resolve_path()

    def parse(self, raw_data: Path) -> list[dict[str, Any]]:
        with raw_data.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            return [dict(row) for row in reader]

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        field_map: dict[str, str] = dict(self.config.raw.get("field_map", {}) or {})
        aggregate = bool(self.config.raw.get("aggregate_by_parcel", True))
        default_type = (
            self.config.data_types[0] if self.config.data_types else "tax_delinquent"
        )

        def col(std: str) -> str:
            return field_map.get(std, std)

        if not aggregate:
            records: list[DistressRecord] = []
            for row in parsed_rows:
                pin = normalize_parcel_number(row.get(col("parcel_number")))
                if not pin:
                    continue
                owner = str(row.get(col("owner_name")) or "").strip()
                addr = str(row.get(col("address")) or "").strip()
                filing_date = _parse_date(row.get(col("power_of_sale_date")))
                amount = _parse_amount(row.get(col("amount")))
                records.append(
                    DistressRecord(
                        source_county=f"{self.config.name}, {self.config.state}",
                        record_type=default_type,
                        case_or_parcel_number=pin,
                        owner_name=owner,
                        address=addr,
                        filing_date=filing_date,
                        amount=amount,
                        raw=dict(row),
                        source_url=f"local://{Path(str(self.config.raw.get('file_path', ''))).name}",
                    )
                )
            return records

        records, self._skipped_count = aggregate_by_parcel(
            parsed_rows,
            source_county=f"{self.config.name}, {self.config.state}",
            record_type=default_type,
            field_map=field_map,
            source_url=f"local://{Path(str(self.config.raw.get('file_path', ''))).name}",
        )
        return records

    def run(self) -> ScrapeResult:
        self._skipped_count = 0
        try:
            path = self.fetch()
            file_hash = compute_file_sha256(path)
            parsed = self.parse(path)
            records = self.normalize(parsed)
            return ScrapeResult(
                county=self.config.name,
                status="success",
                records=records,
                source_file=path.name,
                file_hash=file_hash,
                skipped_count=self._skipped_count,
            )
        except Exception as exc:
            return ScrapeResult(
                county=self.config.name,
                status="failed",
                error=str(exc),
            )
