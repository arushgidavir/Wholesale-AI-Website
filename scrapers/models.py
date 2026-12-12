from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class CountyConfig:
    name: str
    state: str
    fips_code: str
    platform: str
    base_url: str
    requires_login: bool = False
    credential_env_prefix: str = ""
    data_types: list[str] = field(default_factory=list)
    schedule: str = "daily"
    active: bool = True
    robots_override: bool = False
    notes: str = ""
    parcels: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: Path) -> CountyConfig:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls(
            name=str(data["name"]),
            state=str(data["state"]),
            fips_code=str(data["fips_code"]),
            platform=str(data["platform"]),
            base_url=str(data["base_url"]),
            requires_login=bool(data.get("requires_login", False)),
            credential_env_prefix=str(data.get("credential_env_prefix", "")),
            data_types=list(data.get("data_types", [])),
            schedule=str(data.get("schedule", "daily")),
            active=bool(data.get("active", True)),
            robots_override=bool(data.get("robots_override", False)),
            notes=str(data.get("notes", "")),
            parcels=dict(data.get("parcels", {}) or {}),
            raw=data,
        )


@dataclass
class DistressRecord:
    source_county: str
    record_type: str
    case_or_parcel_number: str
    owner_name: str
    address: str
    filing_date: str | None
    amount: float | None
    source_url: str
    party_role: str = "owner"
    status: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    scraped_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def dedupe_key(self) -> tuple[str, str, str, str, str]:
        return (
            self.source_county.strip().lower(),
            self.record_type.strip().lower(),
            self.case_or_parcel_number.strip().lower(),
            self.party_role.strip().lower(),
            self.owner_name.strip().lower(),
        )

    def to_db_row(self) -> dict[str, Any]:
        return {
            "source_county": self.source_county,
            "record_type": self.record_type,
            "case_or_parcel_number": self.case_or_parcel_number,
            "owner_name": self.owner_name,
            "party_role": self.party_role,
            "address": self.address,
            "filing_date": self.filing_date,
            "amount": self.amount,
            "status": self.status,
            "raw": self.raw,
            "source_url": self.source_url,
            "scraped_at": self.scraped_at,
        }


@dataclass
class ScrapeResult:
    county: str
    status: str  # "success" | "partial" | "failed" | "needs_manual_attention" | "skipped_robots"
    records: list[DistressRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    source_file: str | None = None
    file_hash: str | None = None
    skipped_count: int = 0
