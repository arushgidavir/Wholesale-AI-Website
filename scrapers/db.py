from __future__ import annotations

import logging
import os
from typing import Any

from supabase import Client, create_client

from scrapers.models import DistressRecord

logger = logging.getLogger(__name__)


def get_supabase_client() -> Client:
    """Create a server-side Supabase client using SUPABASE_SERVICE_ROLE_KEY."""
    url = os.environ.get("SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not service_key:
        raise EnvironmentError(
            "SUPABASE_URL (or NEXT_PUBLIC_SUPABASE_URL) and SUPABASE_SERVICE_ROLE_KEY "
            "must be set in the environment for server-side scraper storage."
        )
    return create_client(url, service_key)


def upsert_distress_records(records: list[DistressRecord]) -> int:
    """Upsert deduplicated DistressRecord rows into public.distress_records."""
    if not records:
        return 0
    client = get_supabase_client()
    rows: list[dict[str, Any]] = [r.to_db_row() for r in records]
    response = (
        client.table("distress_records")
        .upsert(
            rows,
            on_conflict="source_county,record_type,case_or_parcel_number,party_role,owner_name",
        )
        .execute()
    )
    return len(response.data or [])


def county_had_previous_records(county: str) -> bool:
    """Return True if this county has any prior scrape_runs row with records_found > 0."""
    client = get_supabase_client()
    response = (
        client.table("scrape_runs")
        .select("id")
        .eq("county", county)
        .gt("records_found", 0)
        .limit(1)
        .execute()
    )
    return bool(response.data)


def record_scrape_run(
    *,
    county: str,
    started_at: str,
    finished_at: str,
    status: str,
    records_found: int,
    records_new: int,
    warnings: list[str] | None = None,
    error: str | None = None,
) -> None:
    """Insert a scrape_runs audit row into Supabase."""
    client = get_supabase_client()
    client.table("scrape_runs").insert(
        {
            "county": county,
            "started_at": started_at,
            "finished_at": finished_at,
            "status": status,
            "records_found": records_found,
            "records_new": records_new,
            "warnings": warnings or [],
            "error": error,
        }
    ).execute()
