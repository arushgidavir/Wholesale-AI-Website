from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

LOCAL_FILE_PLATFORMS = frozenset({"local_csv", "pdf_list"})


class CountyConfigError(ValueError):
    """Raised when a county YAML config is invalid or missing required fields."""

    def __init__(self, path: Path, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"Invalid county config {path}: {message}")


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CountyConfigError(path, f"could not read file: {exc}") from exc
    except yaml.YAMLError as exc:
        raise CountyConfigError(path, f"invalid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise CountyConfigError(path, "top-level YAML must be a mapping")
    return data


def _required(data: dict[str, Any], key: str, path: Path) -> Any:
    value = data.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise CountyConfigError(path, f"missing required field '{key}'")
    return value


def _base_url_required(platform: str, data: dict[str, Any]) -> bool:
    """base_url is optional for local-file platforms and configs with a file_path."""
    if platform in LOCAL_FILE_PLATFORMS:
        return False
    if str(data.get("file_path", "") or "").strip():
        return False
    return True


def peek_county_name(path: Path) -> str | None:
    """Best-effort read of a config's name, even if the rest of the file is invalid."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(data, dict) and data.get("name") is not None:
        return str(data["name"])
    return None


@dataclass(frozen=True)
class CountyConfig:
    name: str
    state: str
    fips_code: str
    platform: str
    base_url: str = ""
    requires_login: bool = False
    credential_env_prefix: str = ""
    data_types: list[str] = field(default_factory=list)
    schedule: str = "daily"
    active: bool = True
    robots_override: bool = False
    notes: str = ""
    pdf_layout: dict[str, Any] = field(default_factory=dict)
    parcels: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: Path) -> CountyConfig:
        data = _read_yaml(path)
        platform = str(_required(data, "platform", path))
        base_url = str(data.get("base_url") or "").strip()
        if _base_url_required(platform, data) and not base_url:
            raise CountyConfigError(
                path,
                f"missing required field 'base_url' for platform '{platform}'",
            )
        return cls(
            name=str(_required(data, "name", path)),
            state=str(_required(data, "state", path)),
            fips_code=str(_required(data, "fips_code", path)),
            platform=platform,
            base_url=base_url,
            requires_login=bool(data.get("requires_login", False)),
            credential_env_prefix=str(data.get("credential_env_prefix", "")),
            data_types=list(data.get("data_types", [])),
            schedule=str(data.get("schedule", "daily")),
            active=bool(data.get("active", True)),
            robots_override=bool(data.get("robots_override", False)),
            notes=str(data.get("notes", "")),
            pdf_layout=dict(data.get("pdf_layout", {}) or {}),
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
    duplicate_count: int = 0
