from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from scrapers.db import (
    county_had_previous_records,
    deactivate_missing_records,
    has_identical_file_hash,
    previous_successful_records_found,
    record_scrape_run,
    upsert_distress_records,
)
from scrapers.models import (
    CountyConfig,
    CountyConfigError,
    DistressRecord,
    ScrapeResult,
    peek_county_name,
)
from scrapers.registry import get_scraper

logger = logging.getLogger(__name__)

COUNTIES_DIR = Path(__file__).resolve().parent / "counties"


def iter_county_config_paths(counties_dir: Path = COUNTIES_DIR) -> list[Path]:
    """Return real county config paths, never files from a drafts/ directory."""
    if not counties_dir.exists():
        return []
    resolved_dir = counties_dir.resolve()
    paths: list[Path] = []
    for path in sorted(counties_dir.glob("*.yaml")):
        if not path.is_file():
            continue
        if path.parent.resolve() != resolved_dir:
            continue
        if path.parent.name == "drafts":
            continue
        paths.append(path)
    return paths


def load_counties(counties_dir: Path = COUNTIES_DIR) -> list[CountyConfig]:
    """Load all valid county configs, warning about and skipping broken files."""
    configs: list[CountyConfig] = []
    for path in iter_county_config_paths(counties_dir):
        try:
            configs.append(CountyConfig.from_yaml(path))
        except CountyConfigError as exc:
            logger.warning("Skipping county config: %s", exc)
        except Exception as exc:  # noqa: BLE001 - one bad file must not block others
            logger.warning("Skipping county config %s: %s", path.name, exc)
    return configs


def find_county(
    county_name: str, counties_dir: Path = COUNTIES_DIR
) -> CountyConfig | None:
    """Find a specific county, raising a clear error if its config is broken."""
    key = county_name.strip().lower()
    if not key:
        return None
    paths = iter_county_config_paths(counties_dir)

    # Prefer an exact filename match so a broken target still raises its clear error.
    for path in paths:
        if path.stem.lower() == key:
            return CountyConfig.from_yaml(path)

    for path in paths:
        try:
            config = CountyConfig.from_yaml(path)
        except CountyConfigError as exc:
            name = (peek_county_name(path) or "").strip().lower()
            if name == key:
                raise
            logger.warning("Skipping county config: %s", exc)
            continue
        if config.name.lower() == key:
            return config
    return None


def dedupe_records(records: list[DistressRecord]) -> list[DistressRecord]:
    """Deduplicate records in-memory by (source_county, record_type, case_or_parcel_number, party_role, owner_name)."""
    seen: dict[tuple[str, str, str, str, str], DistressRecord] = {}
    for rec in records:
        key = rec.dedupe_key()
        seen[key] = rec
    return list(seen.values())


def run_county(
    config: CountyConfig, *, dry_run: bool = False, force: bool = False
) -> ScrapeResult:
    """Run a single county scraper, dedupe, and optionally upsert to Supabase."""
    started_at = datetime.now(timezone.utc).isoformat()
    scraper = get_scraper(config)
    result = scraper.run()

    if (
        not dry_run
        and not force
        and result.status == "success"
        and result.file_hash
        and has_identical_file_hash(config.name, result.file_hash)
    ):
        logger.info(
            "[%s] Skipping re-import: identical file_hash (%s)",
            config.name,
            result.file_hash[:12],
        )
        result.warnings.append("Skipped re-import: identical file hash (use --force to override).")
        return result

    pre_dedupe_count = len(result.records)
    deduped = dedupe_records(result.records)
    result.records = deduped
    result.duplicate_count = pre_dedupe_count - len(deduped)

    records_found = len(deduped)
    records_new = 0

    if (
        not dry_run
        and result.status == "success"
        and records_found > 0
    ):
        previous_found = previous_successful_records_found(config.name)
        if previous_found is not None and records_found < previous_found * 0.7:
            warning = (
                f"Record count dropped from {previous_found} to {records_found} "
                f"for {config.name} (>30%); marking run partial and skipping "
                "deactivation."
            )
            logger.warning("[%s] %s", config.name, warning)
            result.status = "partial"
            result.warnings.append(warning)

    if not dry_run and result.status in {"success", "partial"}:
        if records_found == 0 and county_had_previous_records(config.name):
            warning = (
                f"Zero records returned for {config.name}, which previously had records."
            )
            logger.warning("[%s] %s", config.name, warning)
            if result.status == "success":
                result.status = "partial"
            result.warnings.append(warning)
        elif deduped:
            records_new = upsert_distress_records(deduped)
            if result.status == "success":
                default_type = (
                    config.data_types[0] if config.data_types else "tax_delinquent"
                )
                active_pins = {r.case_or_parcel_number for r in deduped}
                deactivate_missing_records(
                    source_county=f"{config.name}, {config.state}",
                    record_type=default_type,
                    active_parcels=active_pins,
                )
            else:
                warning = (
                    "Skipped deactivating missing records because the run was partial."
                )
                logger.warning("[%s] %s", config.name, warning)
                result.warnings.append(warning)

    finished_at = datetime.now(timezone.utc).isoformat()

    if not dry_run:
        record_scrape_run(
            county=config.name,
            started_at=started_at,
            finished_at=finished_at,
            status=result.status,
            records_found=records_found,
            records_new=records_new,
            warnings=result.warnings,
            error=result.error,
            source_file=result.source_file,
            file_hash=result.file_hash,
        )

    logger.info(
        "[%s] status=%s found=%d new=%d",
        config.name,
        result.status,
        records_found,
        records_new,
    )
    return result
