from __future__ import annotations

from typing import Any

from scrapers.base import BaseScraper
from scrapers.models import DistressRecord
from scrapers.registry import register_scraper


@register_scraper("tyler_odyssey")
class TylerOdysseyScraperStub(BaseScraper):
    """Stub for Tyler Odyssey court-portal scrapers (to be implemented per county)."""

    def fetch(self) -> Any:
        raise NotImplementedError(
            f"tyler_odyssey scraper is not yet implemented for {self.config.name}"
        )

    def parse(self, raw_data: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        raise NotImplementedError


@register_scraper("pdf_list")
class PdfListScraperStub(BaseScraper):
    """Stub for PDF list scrapers (to be implemented per county)."""

    def fetch(self) -> Any:
        raise NotImplementedError(
            f"pdf_list scraper is not yet implemented for {self.config.name}"
        )

    def parse(self, raw_data: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        raise NotImplementedError


@register_scraper("custom")
class CustomScraperStub(BaseScraper):
    """Stub for custom county portal scrapers."""

    def fetch(self) -> Any:
        raise NotImplementedError(
            f"custom scraper is not yet implemented for {self.config.name}"
        )

    def parse(self, raw_data: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        raise NotImplementedError
