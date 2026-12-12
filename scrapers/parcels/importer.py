from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timezone
from typing import Any, Iterable

from scrapers.db import get_supabase_client
from scrapers.http_utils import fetch_with_backoff
from scrapers.models import CountyConfig
from scrapers.normalize import normalize_address, normalize_owner_name

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 500


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(str(val).replace("$", "").replace(",", "").strip())
    except ValueError:
        return None


def map_parcel_row(
    row: dict[str, Any],
    *,
    config: CountyConfig,
    field_map: dict[str, str],
    source_url: str,
) -> dict[str, Any] | None:
    """Map a raw county parcel row to the public.parcels schema using field_map."""

    def get_field(std_name: str) -> str:
        col = field_map.get(std_name, std_name)
        val = row.get(col)
        return str(val).strip() if val is not None else ""

    parcel_number = get_field("parcel_number")
    if not parcel_number:
        return None

    situs_raw = get_field("situs_address")
    situs_norm = normalize_address(situs_raw).normalized

    mailing_raw = get_field("mailing_address")
    mailing_norm = normalize_address(mailing_raw).normalized

    owner_raw = get_field("owner_name")
    owner_norm = normalize_owner_name(owner_raw)

    is_absentee = bool(
        situs_norm and mailing_norm and situs_norm != mailing_norm
    )

    return {
        "county_fips": config.fips_code,
        "state": config.state,
        "parcel_number": parcel_number,
        "situs_address": situs_raw,
        "situs_address_normalized": situs_norm,
        "city": get_field("city"),
        "zip": get_field("zip"),
        "owner_name": owner_raw,
        "owner_name_normalized": owner_norm.normalized,
        "owner_is_entity": owner_norm.is_entity,
        "owner_has_estate_indicator": owner_norm.has_estate_indicator,
        "mailing_address": mailing_raw,
        "mailing_address_normalized": mailing_norm,
        "is_absentee_owner": is_absentee,
        "assessed_value": _to_float(row.get(field_map.get("assessed_value", "assessed_value"))),
        "lat": _to_float(row.get(field_map.get("lat", "lat"))),
        "lng": _to_float(row.get(field_map.get("lng", "lng"))),
        "source_url": source_url,
        "raw": dict(row),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def iter_csv_parcels(
    url: str, *, robots_override: bool = False
) -> Iterable[dict[str, Any]]:
    """Fetch a parcel CSV respectfully and yield parsed rows."""
    resp = fetch_with_backoff(url, robots_override=robots_override)
    reader = csv.DictReader(io.StringIO(resp.text))
    for row in reader:
        yield dict(row)


def iter_arcgis_rest_parcels(
    url: str, *, robots_override: bool = False, page_size: int = 1000
) -> Iterable[dict[str, Any]]:
    """Fetch parcel features from an ArcGIS REST FeatureServer/MapServer query endpoint."""
    offset = 0
    while True:
        sep = "&" if "?" in url else "?"
        paged_url = (
            f"{url}{sep}where=1%3D1&outFields=*&f=json"
            f"&resultOffset={offset}&resultRecordCount={page_size}"
        )
        resp = fetch_with_backoff(paged_url, robots_override=robots_override)
        data = resp.json()
        features = data.get("features", [])
        if not features:
            break
        for feat in features:
            attrs = dict(feat.get("attributes") or {})
            geom = feat.get("geometry") or {}
            if "x" in geom and "y" in geom:
                attrs.setdefault("lng", geom["x"])
                attrs.setdefault("lat", geom["y"])
            yield attrs
        if not data.get("exceededTransferLimit") and len(features) < page_size:
            break
        offset += len(features)


def iter_socrata_parcels(
    url: str, *, robots_override: bool = False, page_size: int = 1000
) -> Iterable[dict[str, Any]]:
    """Fetch parcel rows from a Socrata SODA JSON endpoint."""
    offset = 0
    while True:
        sep = "&" if "?" in url else "?"
        paged_url = f"{url}{sep}$limit={page_size}&$offset={offset}"
        resp = fetch_with_backoff(paged_url, robots_override=robots_override)
        rows = resp.json()
        if not rows:
            break
        for row in rows:
            yield dict(row)
        if len(rows) < page_size:
            break
        offset += len(rows)


def upsert_parcel_batches(
    rows: Iterable[dict[str, Any]], *, batch_size: int = DEFAULT_BATCH_SIZE
) -> int:
    """Upsert mapped parcel rows into public.parcels in batches."""
    client = get_supabase_client()
    total = 0
    batch: list[dict[str, Any]] = []

    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            client.table("parcels").upsert(
                batch, on_conflict="county_fips,parcel_number"
            ).execute()
            total += len(batch)
            batch.clear()

    if batch:
        client.table("parcels").upsert(
            batch, on_conflict="county_fips,parcel_number"
        ).execute()
        total += len(batch)

    return total


def import_parcels_for_county(
    config: CountyConfig, *, dry_run: bool = False
) -> int:
    """Import parcels for a county using its YAML `parcels` config."""
    parcels_cfg = config.parcels
    if not parcels_cfg:
        raise ValueError(f"County '{config.name}' has no `parcels` section in its YAML.")

    source_type = str(parcels_cfg.get("source_type", "")).lower()
    url = str(parcels_cfg.get("url", ""))
    field_map = dict(parcels_cfg.get("field_map", {}) or {})
    if not url:
        raise ValueError(f"County '{config.name}' parcels.url is required.")

    if source_type == "csv":
        raw_iter = iter_csv_parcels(url, robots_override=config.robots_override)
    elif source_type == "arcgis_rest":
        raw_iter = iter_arcgis_rest_parcels(url, robots_override=config.robots_override)
    elif source_type == "socrata":
        raw_iter = iter_socrata_parcels(url, robots_override=config.robots_override)
    elif source_type == "geojson":
        raise NotImplementedError("geojson parcel adapter is not yet implemented.")
    else:
        raise ValueError(f"Unsupported parcels.source_type: {source_type!r}")

    mapped = (
        m
        for raw in raw_iter
        if (
            m := map_parcel_row(
                raw, config=config, field_map=field_map, source_url=url
            )
        )
        is not None
    )

    if dry_run:
        count = sum(1 for _ in mapped)
        logger.info("[%s] Dry-run mapped %d parcels", config.name, count)
        return count

    count = upsert_parcel_batches(mapped)
    logger.info("[%s] Upserted %d parcels", config.name, count)
    return count
