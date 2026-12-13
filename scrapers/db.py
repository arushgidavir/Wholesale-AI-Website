from __future__ import annotations

import logging
import os
from typing import Any

from supabase import Client, create_client

from scrapers.env import load_scrapers_env
from scrapers.models import DistressRecord

logger = logging.getLogger(__name__)


def get_supabase_client() -> Client:
    """Create a server-side Supabase client using SUPABASE_SERVICE_ROLE_KEY."""
    load_scrapers_env()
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
    rows: list[dict[str, Any]] = []
    for r in records:
        row = r.to_db_row()
        row["last_seen_at"] = r.scraped_at
        row["is_active"] = True
        rows.append(row)
    response = (
        client.table("distress_records")
        .upsert(
            rows,
            on_conflict="source_county,record_type,case_or_parcel_number,party_role,owner_name",
        )
        .execute()
    )
    return len(response.data or [])


def deactivate_missing_records(
    *, source_county: str, record_type: str, active_parcels: set[str]
) -> int:
    """Mark records for (source_county, record_type) not in active_parcels as is_active=False."""
    client = get_supabase_client()
    resp = (
        client.table("distress_records")
        .select("id,case_or_parcel_number")
        .eq("source_county", source_county)
        .eq("record_type", record_type)
        .eq("is_active", True)
        .execute()
    )
    to_deactivate = [
        r["id"]
        for r in (resp.data or [])
        if r["case_or_parcel_number"] not in active_parcels
    ]
    if to_deactivate:
        client.table("distress_records").update({"is_active": False}).in_(
            "id", to_deactivate
        ).execute()
    return len(to_deactivate)


def has_identical_file_hash(county: str, file_hash: str) -> bool:
    """Return True if this county already has a successful scrape_runs row with the same file_hash."""
    client = get_supabase_client()
    resp = (
        client.table("scrape_runs")
        .select("id")
        .eq("county", county)
        .eq("file_hash", file_hash)
        .eq("status", "success")
        .limit(1)
        .execute()
    )
    return bool(resp.data)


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


def previous_successful_records_found(county: str) -> int | None:
    """Return records_found from the latest successful run with records, if any."""
    client = get_supabase_client()
    response = (
        client.table("scrape_runs")
        .select("records_found")
        .eq("county", county)
        .eq("status", "success")
        .gt("records_found", 0)
        .order("finished_at", desc=True)
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    return int(response.data[0].get("records_found") or 0)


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
    source_file: str | None = None,
    file_hash: str | None = None,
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
            "source_file": source_file,
            "file_hash": file_hash,
        }
    ).execute()
