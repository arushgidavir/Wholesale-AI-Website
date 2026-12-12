from __future__ import annotations

import re
from dataclasses import dataclass

DIRECTIONALS: dict[str, str] = {
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
    "NORTHEAST": "NE",
    "NORTHWEST": "NW",
    "SOUTHEAST": "SE",
    "SOUTHWEST": "SW",
}

STREET_SUFFIXES: dict[str, str] = {
    "STREET": "ST",
    "STR": "ST",
    "AVENUE": "AVE",
    "AV": "AVE",
    "BOULEVARD": "BLVD",
    "DRIVE": "DR",
    "ROAD": "RD",
    "LANE": "LN",
    "COURT": "CT",
    "CIRCLE": "CIR",
    "PLACE": "PL",
    "TERRACE": "TER",
    "WAY": "WAY",
    "PARKWAY": "PKWY",
    "HIGHWAY": "HWY",
    "TRAIL": "TRL",
}

UNIT_PATTERN = re.compile(
    r"(?:(?:\b(?:APT|APARTMENT|UNIT|STE|SUITE|BLDG|BUILDING|FL|FLOOR|LOT|RM|ROOM)\b)|#)\s*([A-Z0-9-]+)\b",
    re.IGNORECASE,
)

NAME_SUFFIXES = {"JR", "SR", "II", "III", "IV", "V"}

ENTITY_KEYWORDS = (
    "LLC",
    "L L C",
    "INC",
    "INCORPORATED",
    "CORP",
    "CORPORATION",
    "LP",
    "LLP",
    "TRUST",
    "REVOCABLE",
    "IRREVOCABLE",
    "BANK",
    "MORTGAGE",
    "ASSOCIATION",
    "HOLDINGS",
    "PROPERTIES",
    "PARTNERS",
    "ENTERPRISES",
)

ESTATE_INDICATORS = (
    "ESTATE OF",
    "EST OF",
    "HEIRS OF",
    "DECEASED",
    "C/O ESTATE",
    "CO ESTATE",
)


@dataclass(frozen=True)
class NormalizedAddress:
    normalized: str
    unit: str


@dataclass(frozen=True)
class NormalizedOwner:
    normalized: str
    is_entity: bool
    has_estate_indicator: bool


def normalize_parcel_number(raw: str | None) -> str:
    """Normalize a PIN/APN as a string, preserving leading zeros and stripping dashes/spaces."""
    if raw is None:
        return ""
    return re.sub(r"[-\s]+", "", str(raw).strip()).upper()


def normalize_address(raw: str | None) -> NormalizedAddress:
    """Normalize a street address: uppercase, strip punctuation, standardize directionals/suffixes, split unit."""
    if not raw or not raw.strip():
        return NormalizedAddress(normalized="", unit="")

    text = raw.upper().strip()

    # Extract unit/apartment before stripping punctuation
    unit = ""
    unit_match = UNIT_PATTERN.search(text)
    if unit_match:
        unit = unit_match.group(1).strip()
        text = UNIT_PATTERN.sub(" ", text)

    # Remove punctuation
    text = re.sub(r"[^\w\s]", " ", text)
    tokens = text.split()

    out_tokens: list[str] = []
    for tok in tokens:
        if tok in DIRECTIONALS:
            out_tokens.append(DIRECTIONALS[tok])
        elif tok in STREET_SUFFIXES:
            out_tokens.append(STREET_SUFFIXES[tok])
        else:
            out_tokens.append(tok)

    return NormalizedAddress(normalized=" ".join(out_tokens), unit=unit)


def normalize_owner_name(raw: str | None) -> NormalizedOwner:
    """Normalize owner name: uppercase, LAST, FIRST -> FIRST LAST, strip suffixes, flag entities/estates."""
    if not raw or not raw.strip():
        return NormalizedOwner(normalized="", is_entity=False, has_estate_indicator=False)

    upper = raw.upper().strip()
    has_estate = any(ind in upper for ind in ESTATE_INDICATORS)
    is_entity = any(re.search(rf"\b{re.escape(kw)}\b", upper) for kw in ENTITY_KEYWORDS)

    # Handle "LAST, FIRST [MIDDLE]" when not an entity
    if "," in upper and not is_entity:
        parts = [p.strip() for p in upper.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            upper = f"{parts[1]} {parts[0]}"

    # Remove punctuation
    cleaned = re.sub(r"[^\w\s]", " ", upper)
    tokens = [tok for tok in cleaned.split() if tok not in NAME_SUFFIXES]

    return NormalizedOwner(
        normalized=" ".join(tokens),
        is_entity=is_entity,
        has_estate_indicator=has_estate,
    )
