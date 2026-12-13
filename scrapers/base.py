from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

from scrapers.auth import ManualAttentionRequired
from scrapers.http_utils import RobotsDisallowedError
from scrapers.models import CountyConfig, DistressRecord, ScrapeResult

logger = logging.getLogger(__name__)


class BaseScraper(ABC):
    """Abstract base class for all county platform scrapers."""

    platform_name: str = ""

    def __init__(self, config: CountyConfig) -> None:
        self.config = config

    @abstractmethod
    def fetch(self) -> Any:
        """Fetch raw data from the county source."""

    @abstractmethod
    def parse(self, raw_data: Any) -> list[dict[str, Any]]:
        """Parse raw data into intermediate dicts."""

    @abstractmethod
    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        """Normalize parsed dicts into DistressRecord instances."""

    def run(self) -> ScrapeResult:
        """Execute fetch -> parse -> normalize with standard status handling."""
        try:
            raw_data = self.fetch()
            parsed = self.parse(raw_data)
            records = self.normalize(parsed)
            return ScrapeResult(
                county=self.config.name,
                status="success",
                records=records,
                source_file=getattr(self, "_source_file", None),
                file_hash=getattr(self, "_file_hash", None),
                skipped_count=getattr(self, "_skipped_count", 0),
            )
        except RobotsDisallowedError as exc:
            logger.warning("[%s] Skipped due to robots.txt: %s", self.config.name, exc)
            return ScrapeResult(
                county=self.config.name,
                status="skipped_robots",
                warnings=[str(exc)],
            )
        except ManualAttentionRequired as exc:
            logger.warning("[%s] Needs manual attention: %s", self.config.name, exc)
            return ScrapeResult(
                county=self.config.name,
                status="needs_manual_attention",
                error=str(exc),
            )
        except Exception as exc:
            logger.exception("[%s] Scrape failed: %s", self.config.name, exc)
            return ScrapeResult(
                county=self.config.name,
                status="failed",
                error=str(exc),
            )
