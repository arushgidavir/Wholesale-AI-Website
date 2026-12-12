from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from scrapers.db import record_scrape_run, upsert_distress_records
from scrapers.models import CountyConfig, DistressRecord, ScrapeResult
from scrapers.registry import get_scraper

logger = logging.getLogger(__name__)

COUNTIES_DIR = Path(__file__).resolve().parent / "counties"


def load_counties(counties_dir: Path = COUNTIES_DIR) -> list[CountyConfig]:
    if not counties_dir.exists():
        return []
    configs: list[CountyConfig] = []
    for path in sorted(counties_dir.glob("*.yaml")):
        configs.append(CountyConfig.from_yaml(path))
    return configs


def dedupe_records(records: list[DistressRecord]) -> list[DistressRecord]:
    """Deduplicate records in-memory by (source_county, record_type, case_or_parcel_number)."""
    seen: dict[tuple[str, str, str], DistressRecord] = {}
    for rec in records:
        key = rec.dedupe_key()
        seen[key] = rec
    return list(seen.values())


def run_county(config: CountyConfig, *, dry_run: bool = False) -> ScrapeResult:
    """Run a single county scraper, dedupe, and optionally upsert to Supabase."""
    started_at = datetime.now(timezone.utc).isoformat()
    scraper = get_scraper(config)
    result = scraper.run()

    deduped = dedupe_records(result.records)
    result.records = deduped

    records_found = len(deduped)
    records_new = 0

    if not dry_run and result.status == "success" and deduped:
        records_new = upsert_distress_records(deduped)

    if not dry_run:
        record_scrape_run(
            county=config.name,
            started_at=started_at,
            status=result.status,
            records_found=records_found,
            records_new=records_new,
            error=result.error,
        )

    logger.info(
        "[%s] status=%s found=%d new=%d",
        config.name,
        result.status,
        records_found,
        records_new,
    )
    return result
