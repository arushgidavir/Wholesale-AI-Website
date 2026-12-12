from __future__ import annotations

from typing import Type

from scrapers.base import BaseScraper
from scrapers.models import CountyConfig

_REGISTRY: dict[str, Type[BaseScraper]] = {}


def register_scraper(platform: str):
    """Decorator to register a BaseScraper subclass for a platform name."""

    def decorator(cls: Type[BaseScraper]) -> Type[BaseScraper]:
        _REGISTRY[platform] = cls
        cls.platform_name = platform
        return cls

    return decorator


def get_scraper(config: CountyConfig) -> BaseScraper:
    """Instantiate the registered scraper for the given CountyConfig."""
    # Ensure platform modules are imported so decorators run.
    import scrapers.platforms  # noqa: F401

    cls = _REGISTRY.get(config.platform)
    if cls is None:
        available = ", ".join(sorted(_REGISTRY.keys())) or "(none)"
        raise ValueError(
            f"Unknown platform '{config.platform}' for county '{config.name}'. "
            f"Available platforms: {available}"
        )
    return cls(config)


def list_platforms() -> list[str]:
    import scrapers.platforms  # noqa: F401

    return sorted(_REGISTRY.keys())
