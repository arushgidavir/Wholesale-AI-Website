from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from scrapers.db import get_supabase_client
from scrapers.http_utils import fetch_with_backoff
from scrapers.models import CountyConfig
from scrapers.normalize import (
    normalize_address,
    normalize_owner_name,
    normalize_parcel_number,
)

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 2000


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

    parcel_number = normalize_parcel_number(get_field("parcel_number"))
    if not parcel_number:
        return None

    situs_raw = get_field("situs_address")
    if not situs_raw:
        situs_parts = [
            get_field("situs_street_number"),
            get_field("situs_street_name"),
            get_field("situs_street_type"),
        ]
        unit_part = get_field("situs_unit_number")
        situs_raw = " ".join(p for p in situs_parts if p)
        if unit_part:
            situs_raw = f"{situs_raw} Unit {unit_part}".strip()
    situs_norm = normalize_address(situs_raw).normalized

    mailing_raw = get_field("mailing_address")
    mailing_norm = normalize_address(mailing_raw).normalized

    legal_parties = [
        get_field(k)
        for k in ("legal_party_1", "legal_party_2", "legal_party_3", "legal_party_4")
    ]
    legal_joined = "; ".join(p for p in legal_parties if p)
    owner_raw = legal_joined or get_field("owner_name") or get_field("mail_name")
    owner_norm = normalize_owner_name(owner_raw)

    assessed = _to_float(row.get(field_map.get("assessed_value", "assessed_value")))
    if assessed is None:
        land = _to_float(row.get(field_map.get("land_value", "land_value")))
        imp = _to_float(row.get(field_map.get("improvements_value", "improvements_value")))
        if land is not None or imp is not None:
            assessed = (land or 0.0) + (imp or 0.0)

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
        "owner_name": owner_raw or None,
        "owner_name_normalized": owner_norm.normalized,
        "owner_is_entity": owner_norm.is_entity,
        "owner_has_estate_indicator": owner_norm.has_estate_indicator,
        "mailing_address": mailing_raw,
        "mailing_address_normalized": mailing_norm,
        "is_absentee_owner": is_absentee,
        "assessed_value": assessed,
        "lat": _to_float(row.get(field_map.get("lat", "lat"))),
        "lng": _to_float(row.get(field_map.get("lng", "lng"))),
        "source_url": source_url,
        "raw": dict(row),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def iter_local_csv_parcels(file_path: str) -> Iterable[dict[str, Any]]:
    """Stream a local parcel CSV line-by-line without loading the whole file into memory."""
    path = Path(file_path)
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.exists():
        raise FileNotFoundError(f"Local parcel CSV not found: {path.name}")
    if path.stat().st_size == 0:
        raise ValueError(f"Local parcel CSV is empty: {path.name}")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            yield dict(row)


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
    rows: Iterable[dict[str, Any]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress_callback: Callable[[int], None] | None = None,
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
            if progress_callback:
                progress_callback(total)

    if batch:
        client.table("parcels").upsert(
            batch, on_conflict="county_fips,parcel_number"
        ).execute()
        total += len(batch)
        if progress_callback:
            progress_callback(total)

    return total


def import_parcels_for_county(
    config: CountyConfig,
    *,
    dry_run: bool = False,
    progress_callback: Callable[[int], None] | None = None,
) -> int:
    """Import parcels for a county using its YAML `parcels` config."""
    parcels_cfg = config.parcels
    if not parcels_cfg:
        raise ValueError(f"County '{config.name}' has no `parcels` section in its YAML.")

    source_type = str(parcels_cfg.get("source_type", "")).lower()
    url = str(parcels_cfg.get("url", ""))
    file_path = str(parcels_cfg.get("file_path", ""))
    field_map = dict(parcels_cfg.get("field_map", {}) or {})

    if source_type == "local_csv":
        if not file_path:
            raise ValueError(f"County '{config.name}' parcels.file_path is required.")
        raw_iter = iter_local_csv_parcels(file_path)
        source_label = f"local://{Path(file_path).name}"
    elif source_type == "csv":
        if not url:
            raise ValueError(f"County '{config.name}' parcels.url is required.")
        raw_iter = iter_csv_parcels(url, robots_override=config.robots_override)
        source_label = url
    elif source_type == "arcgis_rest":
        if not url:
            raise ValueError(f"County '{config.name}' parcels.url is required.")
        raw_iter = iter_arcgis_rest_parcels(url, robots_override=config.robots_override)
        source_label = url
    elif source_type == "socrata":
        if not url:
            raise ValueError(f"County '{config.name}' parcels.url is required.")
        raw_iter = iter_socrata_parcels(url, robots_override=config.robots_override)
        source_label = url
    elif source_type == "geojson":
        raise NotImplementedError("geojson parcel adapter is not yet implemented.")
    else:
        raise ValueError(f"Unsupported parcels.source_type: {source_type!r}")

    mapped = (
        m
        for raw in raw_iter
        if (
            m := map_parcel_row(
                raw, config=config, field_map=field_map, source_url=source_label
            )
        )
        is not None
    )

    if dry_run:
        count = sum(1 for _ in mapped)
        logger.info("[%s] Dry-run mapped %d parcels", config.name, count)
        return count

    count = upsert_parcel_batches(mapped, progress_callback=progress_callback)
    logger.info("[%s] Upserted %d parcels", config.name, count)
    return count
