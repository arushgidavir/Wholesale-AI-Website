from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz

from scrapers.db import get_supabase_client
from scrapers.models import CountyConfig
from scrapers.normalize import (
    normalize_address,
    normalize_owner_name,
    normalize_parcel_number,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MatchCandidate:
    distress_record_id: str
    parcel_id: str
    match_method: str  # 'parcel_number' | 'address' | 'owner_name' | 'estate_of'
    confidence: float
    status: str  # 'auto' | 'needs_review'

    def to_db_row(self) -> dict[str, Any]:
        return {
            "distress_record_id": self.distress_record_id,
            "parcel_id": self.parcel_id,
            "match_method": self.match_method,
            "confidence": round(self.confidence, 4),
            "status": self.status,
        }


def match_record_to_parcels(
    record: dict[str, Any],
    parcels: list[dict[str, Any]],
) -> list[MatchCandidate]:
    """Match a single distress_record dict against a county's parcels in priority order."""
    rec_id = str(record["id"])
    rec_parcel = normalize_parcel_number(record.get("case_or_parcel_number"))
    rec_addr_norm = normalize_address(record.get("address")).normalized
    rec_type = str(record.get("record_type") or "").strip().lower()
    rec_owner = normalize_owner_name(record.get("owner_name"))

    # 1. Exact normalized parcel number within the county (confidence 0.98)
    if rec_parcel:
        parcel_hits = [
            p
            for p in parcels
            if normalize_parcel_number(p.get("parcel_number")) == rec_parcel
        ]
        if parcel_hits:
            if len(parcel_hits) == 1:
                return [
                    MatchCandidate(
                        distress_record_id=rec_id,
                        parcel_id=str(parcel_hits[0]["id"]),
                        match_method="parcel_number",
                        confidence=0.98,
                        status="auto",
                    )
                ]
            return [
                MatchCandidate(
                    distress_record_id=rec_id,
                    parcel_id=str(p["id"]),
                    match_method="parcel_number",
                    confidence=0.80,
                    status="needs_review",
                )
                for p in parcel_hits
            ]

    # 2. Exact normalized address within the county (confidence 0.90)
    if rec_addr_norm:
        addr_hits = [
            p
            for p in parcels
            if p.get("situs_address_normalized") == rec_addr_norm
        ]
        if addr_hits:
            if len(addr_hits) == 1:
                return [
                    MatchCandidate(
                        distress_record_id=rec_id,
                        parcel_id=str(addr_hits[0]["id"]),
                        match_method="address",
                        confidence=0.90,
                        status="auto",
                    )
                ]
            return [
                MatchCandidate(
                    distress_record_id=rec_id,
                    parcel_id=str(p["id"]),
                    match_method="address",
                    confidence=0.75,
                    status="needs_review",
                )
                for p in addr_hits
            ]

    # 3. Probate records only: decedent name vs owner_name_normalized (including ESTATE OF)
    if rec_type == "probate" and rec_owner.normalized:
        fuzzy_hits: list[MatchCandidate] = []
        for p in parcels:
            p_owner_norm = str(p.get("owner_name_normalized") or "")
            if not p_owner_norm:
                continue

            # Strip leading estate indicator for comparison if present
            decedent_target = p_owner_norm
            is_estate_match = bool(p.get("owner_has_estate_indicator"))
            for prefix in ("ESTATE OF ", "EST OF ", "HEIRS OF ", "C O ESTATE "):
                if decedent_target.startswith(prefix):
                    decedent_target = decedent_target[len(prefix) :].strip()
                    is_estate_match = True
                    break

            score = fuzz.token_sort_ratio(rec_owner.normalized, decedent_target) / 100.0
            if score < 0.75:
                continue

            addr_boost = 0.0
            if rec_addr_norm and (
                p.get("situs_address_normalized") == rec_addr_norm
                or p.get("mailing_address_normalized") == rec_addr_norm
            ):
                addr_boost = 0.12

            confidence = min(0.95, score * 0.85 + addr_boost)
            # Never auto-confirm name-only matches; anything below 0.85 is needs_review
            status = "auto" if (addr_boost > 0 and confidence >= 0.85) else "needs_review"
            method = "estate_of" if is_estate_match else "owner_name"

            fuzzy_hits.append(
                MatchCandidate(
                    distress_record_id=rec_id,
                    parcel_id=str(p["id"]),
                    match_method=method,
                    confidence=confidence,
                    status=status,
                )
            )

        if fuzzy_hits:
            if len(fuzzy_hits) > 1:
                return [
                    MatchCandidate(
                        distress_record_id=m.distress_record_id,
                        parcel_id=m.parcel_id,
                        match_method=m.match_method,
                        confidence=min(m.confidence, 0.80),
                        status="needs_review",
                    )
                    for m in fuzzy_hits
                ]
            return fuzzy_hits

    return []


def match_county(config: CountyConfig, *, dry_run: bool = False) -> int:
    """Match all distress_records for a county against its parcels."""
    client = get_supabase_client()
    source_county = f"{config.name}, {config.state}"

    records_resp = (
        client.table("distress_records")
        .select("*")
        .eq("source_county", source_county)
        .execute()
    )
    records = records_resp.data or []

    parcels_resp = (
        client.table("parcels")
        .select("*")
        .eq("county_fips", config.fips_code)
        .execute()
    )
    parcels = parcels_resp.data or []

    all_matches: list[dict[str, Any]] = []
    for rec in records:
        hits = match_record_to_parcels(rec, parcels)
        all_matches.extend(h.to_db_row() for h in hits)

    if not dry_run and all_matches:
        client.table("record_matches").upsert(
            all_matches, on_conflict="distress_record_id,parcel_id"
        ).execute()

    return len(all_matches)


def count_needs_owner(leads: list[dict[str, Any]]) -> int:
    """Count leads that have an address but no owner name."""
    return sum(
        1
        for lead in leads
        if str(lead.get("address") or "").strip()
        and not str(lead.get("owner_name") or "").strip()
    )


def generate_match_report() -> dict[str, Any]:
    """Return counts by method/status, leads needing owners, and lowest-confidence matches."""
    client = get_supabase_client()
    resp = (
        client.table("record_matches")
        .select("id,distress_record_id,parcel_id,match_method,confidence,status")
        .order("confidence", desc=False)
        .execute()
    )
    rows = resp.data or []

    leads_resp = (
        client.table("distress_records")
        .select("address,owner_name")
        .neq("address", "")
        .execute()
    )
    needs_owner = count_needs_owner(leads_resp.data or [])

    by_method = Counter(r["match_method"] for r in rows)
    by_status = Counter(r["status"] for r in rows)
    lowest_20 = rows[:20]
    return {
        "total": len(rows),
        "by_method": dict(by_method),
        "by_status": dict(by_status),
        "needs_owner": needs_owner,
        "lowest_20": lowest_20,
    }
