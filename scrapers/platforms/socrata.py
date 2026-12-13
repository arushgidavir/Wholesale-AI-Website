from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from urllib.parse import quote, urlencode

from scrapers.aggregate import aggregate_by_parcel
from scrapers.base import BaseScraper
from scrapers.http_utils import fetch_with_backoff
from scrapers.models import DistressRecord
from scrapers.registry import register_scraper

logger = logging.getLogger(__name__)


@register_scraper("socrata")
class SocrataScraper(BaseScraper):
    """Download a public Socrata/SODA dataset and aggregate delinquent rows by parcel."""

    def _metadata_url(self) -> str:
        explicit = str(self.config.raw.get("metadata_url", "") or "").strip()
        if explicit:
            return explicit
        dataset_id = str(self.config.raw.get("dataset_id", "") or "").strip()
        if dataset_id and "/resource/" in self.config.base_url:
            portal = self.config.base_url.split("/resource/", 1)[0]
            return f"{portal}/api/views/{dataset_id}.json"
        return ""

    def _page_url(self, offset: int, limit: int) -> str:
        params: dict[str, Any] = {
            "$limit": str(limit),
            "$offset": str(offset),
            "$order": ":id",
        }
        select_fields = self.config.raw.get("select_fields") or []
        if select_fields:
            params["$select"] = ",".join(str(field) for field in select_fields)
        where = str(self.config.raw.get("where", "") or "").strip()
        if where:
            params["$where"] = where
        separator = "&" if "?" in self.config.base_url else "?"
        return f"{self.config.base_url}{separator}{urlencode(params, quote_via=quote)}"

    def fetch(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        metadata_url = self._metadata_url()
        if metadata_url:
            response = fetch_with_backoff(
                metadata_url, robots_override=self.config.robots_override
            )
            payload = response.json()
            metadata = payload if isinstance(payload, dict) else {}

        page_size = int(self.config.raw.get("page_size", 50000))
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            response = fetch_with_backoff(
                self._page_url(offset, page_size),
                robots_override=self.config.robots_override,
            )
            page = response.json()
            if not isinstance(page, list):
                raise ValueError(
                    f"Socrata dataset for {self.config.name} did not return a JSON array."
                )
            rows.extend(page)
            if len(page) < page_size:
                break
            offset += page_size
            if offset > 1_000_000:
                raise ValueError(
                    f"Socrata pagination exceeded 1,000,000 rows for {self.config.name}."
                )

        dataset_id = str(self.config.raw.get("dataset_id", "") or "").strip()
        rows_updated_at = metadata.get("rowsUpdatedAt")
        if dataset_id and rows_updated_at is not None:
            hash_basis = f"{dataset_id}:{rows_updated_at}:{len(rows)}"
        else:
            hash_basis = json.dumps(rows, sort_keys=True, default=str)
        self._file_hash = hashlib.sha256(hash_basis.encode("utf-8")).hexdigest()
        self._source_file = dataset_id or "socrata"
        logger.info(
            "[%s] Fetched %d Socrata row(s) from %s",
            self.config.name,
            len(rows),
            dataset_id or self.config.base_url,
        )
        return {"rows": rows, "metadata": metadata}

    def parse(self, raw_data: dict[str, Any]) -> list[dict[str, Any]]:
        return list(raw_data.get("rows") or [])

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        field_map: dict[str, str] = dict(self.config.raw.get("field_map", {}) or {})
        address_fields = self.config.raw.get("address_fields") or []
        if address_fields:
            for row in parsed_rows:
                parts = [
                    str(row.get(str(field)) or "").strip()
                    for field in address_fields
                ]
                row["_combined_address"] = ", ".join(part for part in parts if part)
            field_map["address"] = "_combined_address"
        detail_fields = self.config.raw.get("detail_fields")
        detail_fields = (
            [str(field) for field in detail_fields] if detail_fields else None
        )
        default_type = (
            self.config.data_types[0] if self.config.data_types else "tax_delinquent"
        )
        records, self._skipped_count = aggregate_by_parcel(
            parsed_rows,
            source_county=f"{self.config.name}, {self.config.state}",
            record_type=default_type,
            field_map=field_map,
            source_url=self.config.base_url,
            detail_fields=detail_fields,
        )
        return records
