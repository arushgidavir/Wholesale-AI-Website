from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pdfplumber

from scrapers.auth import ManualAttentionRequired
from scrapers.base import BaseScraper
from scrapers.http_utils import RobotsDisallowedError, fetch_with_backoff
from scrapers.models import CountyConfig, DistressRecord, ScrapeResult
from scrapers.normalize import normalize_parcel_number
from scrapers.platforms.local_csv import compute_file_sha256
from scrapers.registry import register_scraper

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

DEFAULT_FIELDS = (
    "parcel_number",
    "owner_name",
    "address",
    "amount",
    "tax_year",
)

DEFAULT_HEADER_LABELS: dict[str, tuple[str, ...]] = {
    "parcel_number": ("PARCEL NUMBER", "PARCEL", "APN", "ASSESSOR"),
    "owner_name": ("OWNER NAME", "OWNER", "NAME"),
    "address": ("PROPERTY ADDRESS", "SITUS ADDRESS", "ADDRESS", "LOCATION"),
    "amount": ("AMOUNT", "BALANCE", "TOTAL", "REDEMPTION"),
    "tax_year": ("TAX YEAR", "YEAR", "DEFAULT YEAR"),
}

DEFAULT_HEADER_KEYWORDS = (
    "PARCEL",
    "APN",
    "ASSESSOR",
    "OWNER",
    "ADDRESS",
    "SITUS",
    "AMOUNT",
    "BALANCE",
    "TAX YEAR",
    "YEAR",
)

PAGE_NUMBER_RE = re.compile(r"(?i)^\s*(?:page\s+)?\d{1,3}(?:\s+of\s+\d{1,3})?\s*$")
DATE_LIKE_RE = re.compile(r"^(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}$")
PHONE_LIKE_RE = re.compile(r"^\d{3}[- ]\d{3}[- ]\d{4}$")


@dataclass(frozen=True)
class _PdfLayout:
    fields: tuple[str, ...]
    parcel_re: re.Pattern[str]
    candidate_re: re.Pattern[str]
    separator_re: re.Pattern[str]
    total_re: re.Pattern[str] | None
    header_labels: dict[str, tuple[str, ...]]
    header_keywords: tuple[str, ...]
    record_type: str
    default_tax_year: int | None
    has_owner_name: bool
    has_amount: bool


@dataclass
class _PdfValidation:
    page_counts: dict[int, int]
    candidate_failures: list[dict[str, Any]]
    stated_total: int | None
    expected_total: int
    parsed_total: int
    failed_total: int
    partial: bool


def _parse_amount(raw: Any) -> float | None:
    if raw is None:
        return None
    cleaned = str(raw).strip().replace("$", "").replace(",", "")
    if not cleaned:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _parse_tax_year(raw: Any) -> int | None:
    if raw is None:
        return None
    match = re.search(r"\b(?:19|20)\d{2}\b", str(raw))
    if not match:
        return None
    return int(match.group(0))


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if isinstance(value, (list, tuple)):
        return tuple(str(v).strip() for v in value if str(v).strip())
    return (str(value).strip(),)


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


@register_scraper("pdf_list")
class PdfListScraper(BaseScraper):
    """Parse a tax-defaulted PDF list into one DistressRecord per parcel."""

    def __init__(self, config: CountyConfig) -> None:
        super().__init__(config)
        self._warnings: list[str] = []
        self._validation: _PdfValidation | None = None
        self._source_url: str = ""

    def _layout_config(self) -> _PdfLayout:
        layout = dict(self.config.pdf_layout or self.config.raw.get("pdf_layout", {}) or {})
        columns_cfg = layout.get("columns") or {}
        if isinstance(columns_cfg, list):
            fields = tuple(str(c).strip() for c in columns_cfg if str(c).strip())
            separator = r"\s{2,}"
        elif isinstance(columns_cfg, dict):
            configured_fields = columns_cfg.get("fields") or DEFAULT_FIELDS
            fields = tuple(str(c).strip() for c in configured_fields if str(c).strip())
            separator = str(columns_cfg.get("separator") or r"\s{2,}")
        else:
            fields = DEFAULT_FIELDS
            separator = r"\s{2,}"
        if not fields:
            fields = DEFAULT_FIELDS

        labels_cfg = dict(layout.get("header_labels", {}) or {})
        header_labels: dict[str, tuple[str, ...]] = {}
        for field in fields:
            configured = _as_str_tuple(labels_cfg.get(field))
            if configured:
                header_labels[field] = configured
            elif field in DEFAULT_HEADER_LABELS:
                header_labels[field] = DEFAULT_HEADER_LABELS[field]
            else:
                header_labels[field] = (field.replace("_", " ").upper(),)

        total_pattern = str(layout.get("stated_total_regex") or "").strip()
        total_re = re.compile(total_pattern, re.IGNORECASE) if total_pattern else None

        default_type = (
            str(layout.get("record_type") or "").strip()
            or (self.config.data_types[0] if self.config.data_types else "")
            or "tax_defaulted_power_to_sell"
        )

        default_year_raw = layout.get("default_tax_year")
        try:
            default_year = int(default_year_raw) if default_year_raw is not None else None
        except (TypeError, ValueError):
            default_year = None

        has_owner = _as_bool(
            layout.get("has_owner_name"), "owner_name" in fields
        ) and "owner_name" in fields
        has_amount = _as_bool(
            layout.get("has_amount"), "amount" in fields
        ) and "amount" in fields

        return _PdfLayout(
            fields=fields,
            parcel_re=re.compile(str(layout.get("parcel_number_regex") or r"\b\d{3}-\d{3}-\d{3}\b")),
            candidate_re=re.compile(
                str(layout.get("candidate_parcel_regex") or r"\b\d{2,4}[- ]\d{2,4}[- ]\d{2,4}\b")
            ),
            separator_re=re.compile(separator),
            total_re=total_re,
            header_labels=header_labels,
            header_keywords=_as_str_tuple(layout.get("header_keywords"))
            or DEFAULT_HEADER_KEYWORDS,
            record_type=default_type,
            default_tax_year=default_year,
            has_owner_name=has_owner,
            has_amount=has_amount,
        )

    def _resolve_source(self) -> tuple[Path, str]:
        raw_file_path = str(self.config.raw.get("file_path", "") or "").strip()
        file_path = Path(raw_file_path) if raw_file_path else None
        if file_path is not None and not file_path.is_absolute():
            file_path = Path.cwd() / file_path

        if file_path is not None and file_path.exists():
            if file_path.stat().st_size == 0:
                raise ValueError(
                    f"PDF file is empty for {self.config.name}: {file_path.name}"
                )
            return file_path, f"local://{file_path.name}"

        url = (
            str(self.config.raw.get("url", "") or "").strip()
            or self.config.base_url.strip()
        )
        if not url:
            if file_path is not None:
                raise FileNotFoundError(
                    f"PDF file not found for {self.config.name}: {file_path.name}"
                )
            raise FileNotFoundError(
                f"County '{self.config.name}' has no pdf_list file_path or url configured."
            )

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if file_path is None:
            url_name = Path(urlparse(url).path).name
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", url_name).strip("._")
            if not safe_name.lower().endswith(".pdf"):
                safe_name = ""
            slug = re.sub(r"[^a-z0-9]+", "_", f"{self.config.name}_{self.config.state}".lower()).strip("_")
            file_path = DATA_DIR / (safe_name or f"{slug}_tax_list.pdf")
        file_path.parent.mkdir(parents=True, exist_ok=True)

        response = fetch_with_backoff(
            url, robots_override=self.config.robots_override
        )
        content = response.content
        if not content.startswith(b"%PDF"):
            raise ValueError(
                f"Downloaded content for {self.config.name} is not a PDF."
            )
        file_path.write_bytes(content)
        return file_path, url

    def fetch(self) -> Path:
        path, source_url = self._resolve_source()
        self._source_url = source_url
        return path

    def parse(self, raw_data: Path) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []
        with pdfplumber.open(raw_data) as pdf:
            for page_number, page in enumerate(pdf.pages, start=1):
                text = page.extract_text(layout=True) or ""
                pages.append(
                    {
                        "page_number": page_number,
                        "text": text,
                        "lines": text.splitlines(),
                    }
                )

        total_chars = sum(len(str(p["text"]).strip()) for p in pages)
        if total_chars < 20:
            raise ManualAttentionRequired(
                f"PDF for {self.config.name} has no extractable text. "
                "OCR is not enabled; manual review is required."
            )
        return pages

    def _looks_like_header(self, line: str, layout: _PdfLayout) -> bool:
        upper = line.upper()
        return sum(1 for kw in layout.header_keywords if kw.upper() in upper) >= 2

    def _column_starts(
        self, header_line: str, layout: _PdfLayout
    ) -> list[int] | None:
        upper = header_line.upper()
        positions: dict[str, int] = {}
        for field in layout.fields:
            found = [
                pos
                for label in layout.header_labels.get(field, ())
                if (pos := upper.find(label.upper())) >= 0
            ]
            if found:
                positions[field] = min(found)
        if len(positions) != len(layout.fields):
            return None
        ordered = sorted(layout.fields, key=lambda f: positions[f])
        if tuple(ordered) != layout.fields:
            return None
        return [positions[f] for f in layout.fields]

    def _first_column_text(
        self, line: str, field_starts: list[int] | None, layout: _PdfLayout
    ) -> str:
        if field_starts:
            start = field_starts[0]
            end = field_starts[1] if len(field_starts) > 1 else len(line)
            return line[start:end]
        return layout.separator_re.split(line, maxsplit=1)[0]

    def _cells_from_line(
        self, line: str, field_starts: list[int] | None, layout: _PdfLayout
    ) -> list[str]:
        if field_starts:
            ends = field_starts[1:] + [len(line)]
            return [line[start:end].strip() for start, end in zip(field_starts, ends)]
        return [cell.strip() for cell in layout.separator_re.split(line)]

    def _map_cells(
        self,
        cells: list[str],
        layout: _PdfLayout,
        parcel_token: str,
    ) -> dict[str, str]:
        if len(cells) == len(layout.fields):
            return dict(zip(layout.fields, cells))

        if "parcel_number" in layout.fields:
            parcel_pos = layout.fields.index("parcel_number")
            for index, cell in enumerate(cells):
                if parcel_token in cell:
                    offset = index - parcel_pos
                    mapped: dict[str, str] = {}
                    for field_index, field in enumerate(layout.fields):
                        cell_index = field_index + offset
                        if 0 <= cell_index < len(cells):
                            mapped[field] = cells[cell_index]
                    return mapped

        padded = list(cells) + [""] * max(0, len(layout.fields) - len(cells))
        return dict(zip(layout.fields, padded))

    def _row_from_line(
        self,
        line: str,
        *,
        parcel_token: str,
        field_starts: list[int] | None,
        layout: _PdfLayout,
        page_number: int,
        line_number: int,
    ) -> dict[str, Any]:
        cells = self._cells_from_line(line, field_starts, layout)
        mapped = self._map_cells(cells, layout, parcel_token)
        if field_starts and parcel_token not in mapped.get("parcel_number", ""):
            fallback_cells = self._cells_from_line(line, None, layout)
            mapped = self._map_cells(fallback_cells, layout, parcel_token)

        owner = mapped.get("owner_name", "").strip() if layout.has_owner_name else ""
        address = mapped.get("address", "").strip()
        amount = _parse_amount(mapped.get("amount")) if layout.has_amount else None
        tax_year = _parse_tax_year(mapped.get("tax_year"))
        if tax_year is None:
            tax_year = layout.default_tax_year

        physical_line = line.strip()
        return {
            "parcel_number": normalize_parcel_number(parcel_token),
            "parcel_number_raw": parcel_token,
            "owner_name": owner,
            "address": address,
            "amount": amount,
            "tax_year": tax_year,
            "record_type": layout.record_type,
            "page_number": page_number,
            "line_number": line_number,
            "line": physical_line,
            "lines": [physical_line],
        }

    def _append_continuation(
        self,
        row: dict[str, Any],
        line: str,
        *,
        field_starts: list[int] | None,
        layout: _PdfLayout,
    ) -> bool:
        physical_line = line.strip()
        if not physical_line or len(row.get("lines", [])) >= 8:
            return False

        cells = self._cells_from_line(line, field_starts, layout)
        if field_starts and "parcel_number" in layout.fields:
            parcel_pos = layout.fields.index("parcel_number")
            if parcel_pos < len(cells) and cells[parcel_pos].strip():
                return False
        elif not line[:1].isspace():
            return False

        mapped = dict(zip(layout.fields, cells)) if len(cells) == len(layout.fields) else {}
        if not mapped:
            field = "address" if "address" in layout.fields else "owner_name"
            if field in layout.fields:
                current = str(row.get(field) or "").strip()
                row[field] = f"{current} {physical_line}".strip()
            row.setdefault("lines", []).append(physical_line)
            return True

        appended = False
        for field in layout.fields:
            if field == "parcel_number":
                continue
            value = mapped.get(field, "").strip()
            if not value:
                continue
            current = str(row.get(field) or "").strip()
            if field in {"owner_name", "address"}:
                row[field] = f"{current} {value}".strip()
                appended = True

        row.setdefault("lines", []).append(physical_line)
        return appended

    def _merge_duplicate(
        self, existing: dict[str, Any], incoming: dict[str, Any]
    ) -> None:
        for field in ("owner_name", "address", "amount", "tax_year"):
            if not existing.get(field) and incoming.get(field):
                existing[field] = incoming[field]
        existing["lines"].extend(incoming.get("lines", []))
        existing["line"] = " ".join(str(l) for l in existing["lines"] if l).strip()

    def normalize(self, parsed_rows: list[dict[str, Any]]) -> list[DistressRecord]:
        layout = self._layout_config()
        page_counts: dict[int, int] = {}
        candidate_failures: list[dict[str, Any]] = []
        stated_totals: list[int] = []
        total_warning: str | None = None
        rows: list[dict[str, Any]] = []
        by_parcel: dict[str, dict[str, Any]] = {}
        field_starts: list[int] | None = None

        for page in parsed_rows:
            page_number = int(page.get("page_number") or 0)
            lines = list(page.get("lines") or [])
            current: dict[str, Any] | None = None
            parsed_on_page = 0

            for line_number, raw_line in enumerate(lines, start=1):
                line = str(raw_line).rstrip()
                if not line.strip():
                    continue

                parcel_match = layout.parcel_re.search(line)
                if parcel_match:
                    if current is not None:
                        rows.append(current)
                    current = self._row_from_line(
                        line,
                        parcel_token=parcel_match.group(0),
                        field_starts=field_starts,
                        layout=layout,
                        page_number=page_number,
                        line_number=line_number,
                    )
                    parsed_on_page += 1
                    continue

                if self._looks_like_header(line, layout):
                    starts = self._column_starts(line, layout)
                    if starts:
                        field_starts = starts
                    continue

                if layout.total_re:
                    total_match = layout.total_re.search(line)
                    if total_match:
                        try:
                            stated_totals.append(int(total_match.group(1)))
                        except (TypeError, ValueError):
                            pass
                        continue

                upper = line.upper()
                if "TOTAL" in upper:
                    continue
                if PAGE_NUMBER_RE.match(line):
                    continue

                first_column = self._first_column_text(
                    line, field_starts, layout
                ).strip()
                candidate_match = layout.candidate_re.match(first_column)
                if candidate_match:
                    token = candidate_match.group(0)
                    if not DATE_LIKE_RE.match(token) and not PHONE_LIKE_RE.match(token):
                        candidate_failures.append(
                            {
                                "page": page_number,
                                "line_number": line_number,
                                "token": token,
                            }
                        )
                    continue

                if current is not None:
                    self._append_continuation(
                        current,
                        line,
                        field_starts=field_starts,
                        layout=layout,
                    )

            if current is not None:
                rows.append(current)
            page_counts[page_number] = parsed_on_page

        for row in rows:
            row["line"] = " ".join(str(l) for l in row.get("lines", []) if l).strip()
            parcel = row["parcel_number"]
            if parcel in by_parcel:
                self._merge_duplicate(by_parcel[parcel], row)
            else:
                by_parcel[parcel] = row

        parsed_total = len(rows)
        if len(stated_totals) == 1:
            stated_total: int | None = stated_totals[0]
        else:
            stated_total = None
            if len(stated_totals) > 1:
                total_warning = (
                    f"Found {len(stated_totals)} stated total lines; "
                    "using parsed counts instead of a single total."
                )
        expected_total = (
            stated_total
            if stated_total is not None
            else parsed_total + len(candidate_failures)
        )
        failed_total = max(
            len(candidate_failures), max(0, expected_total - parsed_total)
        )
        failure_ratio = failed_total / expected_total if expected_total else 0.0
        partial = failure_ratio > 0.02

        self._validation = _PdfValidation(
            page_counts=page_counts,
            candidate_failures=candidate_failures,
            stated_total=stated_total,
            expected_total=expected_total,
            parsed_total=parsed_total,
            failed_total=failed_total,
            partial=partial,
        )

        self._warnings = []
        for page_number in sorted(page_counts):
            self._warnings.append(
                f"Page {page_number}: parsed {page_counts[page_number]} parcel row(s)."
            )
        self._warnings.append(f"Parsed {parsed_total} parcel row(s) total.")
        if total_warning:
            self._warnings.append(total_warning)
        if stated_total is not None:
            self._warnings.append(
                f"PDF states {stated_total} record(s); parsed {parsed_total}."
            )
        for failure in candidate_failures:
            self._warnings.append(
                "Failed to parse parcel-like line: "
                f"page {failure['page']}, line {failure['line_number']}, "
                f"token {failure['token']!r}."
            )
        if partial:
            self._warnings.append(
                f"Partial run: {failed_total}/{expected_total} expected row(s) failed "
                f"({failure_ratio:.1%}); threshold is 2%."
            )

        records: list[DistressRecord] = []
        for row in by_parcel.values():
            records.append(
                DistressRecord(
                    source_county=f"{self.config.name}, {self.config.state}",
                    record_type=str(row.get("record_type") or layout.record_type),
                    case_or_parcel_number=str(row["parcel_number"]),
                    owner_name=str(row.get("owner_name") or ""),
                    address=str(row.get("address") or ""),
                    filing_date=None,
                    amount=row.get("amount"),
                    raw={
                        "tax_year": row.get("tax_year"),
                        "line": row.get("line", ""),
                        "lines": list(row.get("lines", [])),
                        "page_number": row.get("page_number"),
                        "line_number": row.get("line_number"),
                        "parcel_number_raw": row.get("parcel_number_raw", ""),
                    },
                    source_url=self._source_url,
                )
            )
        return records

    def run(self) -> ScrapeResult:
        self._warnings = []
        self._validation = None
        try:
            path = self.fetch()
            file_hash = compute_file_sha256(path)
            parsed = self.parse(path)
            records = self.normalize(parsed)
            skipped_count = (
                len(self._validation.candidate_failures) if self._validation else 0
            )
            if self._validation and self._validation.parsed_total == 0:
                return ScrapeResult(
                    county=self.config.name,
                    status="failed",
                    records=records,
                    warnings=list(self._warnings),
                    error=(
                        "PDF contains extractable text but zero parcel rows were parsed."
                    ),
                    source_file=path.name,
                    file_hash=file_hash,
                    skipped_count=skipped_count,
                )
            status = "partial" if self._validation and self._validation.partial else "success"
            return ScrapeResult(
                county=self.config.name,
                status=status,
                records=records,
                warnings=list(self._warnings),
                source_file=path.name,
                file_hash=file_hash,
                skipped_count=skipped_count,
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
            logger.exception("[%s] PDF scrape failed: %s", self.config.name, exc)
            return ScrapeResult(
                county=self.config.name,
                status="failed",
                error=str(exc),
            )
