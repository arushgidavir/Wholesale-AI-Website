from __future__ import annotations

from pathlib import Path
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from scrapers.cli import cmd_pdf_inspect
from scrapers.models import CountyConfig
from scrapers.platforms import pdf_list
from scrapers.platforms.pdf_list import PdfListScraper

WIDTHS = (17, 26, 40, 12, 6)
HEADER = "".join(
    f"{value:<{width}}"
    for value, width in zip(
        ("APN", "OWNER NAME", "ADDRESS", "AMOUNT", "YEAR"), WIDTHS
    )
)
COURIER_SIZE = 9
CHAR_WIDTH = COURIER_SIZE * 0.6
LEFT_MARGIN = 30


def _row(
    apn: str,
    owner: str,
    address: str,
    amount: str,
    year: str,
) -> str:
    return "".join(
        f"{value:<{width}}"
        for value, width in zip((apn, owner, address, amount, year), WIDTHS)
    )


def _draw_page(c: canvas.Canvas, lines: list[tuple[str, float]]) -> None:
    c.setFont("Courier", COURIER_SIZE)
    y = 720
    for text, x_offset in lines:
        c.drawString(LEFT_MARGIN + x_offset, y, text)
        y -= 16


def _make_pdf(path: Path, pages: list[list[tuple[str, float]]]) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter)
    for page_index, lines in enumerate(pages):
        if page_index:
            c.showPage()
        _draw_page(c, lines)
    c.save()
    return path


def _layout() -> dict[str, Any]:
    return {
        "record_type": "tax_defaulted_power_to_sell",
        "parcel_number_regex": r"\b\d{3}-\d{3}-\d{3}\b",
        "candidate_parcel_regex": r"\b\d{2,4}[- ]\d{2,4}[- ]\d{2,4}\b",
        "columns": {
            "fields": [
                "parcel_number",
                "owner_name",
                "address",
                "amount",
                "tax_year",
            ],
            "separator": r"\s{2,}",
        },
        "header_keywords": ["APN", "OWNER", "ADDRESS", "AMOUNT", "YEAR"],
        "stated_total_regex": r"Total parcels:\s*(\d+)",
        "has_owner_name": True,
        "has_amount": True,
        "default_tax_year": 2024,
    }


def _config(pdf_path: Path | None = None, url: str = "") -> CountyConfig:
    raw: dict[str, Any] = {"pdf_layout": _layout()}
    if pdf_path is not None:
        raw["file_path"] = str(pdf_path)
    if url:
        raw["url"] = url
    return CountyConfig(
        name="Riverside",
        state="CA",
        fips_code="06065",
        platform="pdf_list",
        data_types=["tax_defaulted_power_to_sell"],
        pdf_layout=_layout(),
        raw=raw,
    )


def test_pdf_list_handles_headers_page_breaks_wrapped_lines_and_failures(
    tmp_path: Path,
) -> None:
    address_x = (WIDTHS[0] + WIDTHS[1]) * CHAR_WIDTH
    pdf_path = _make_pdf(
        tmp_path / "fake_tax_list.pdf",
        [
            [
                (HEADER, 0),
                (_row("123-456-789", "JOHN DOE", "123 MAIN ST", "1000.00", "2024"), 0),
                ("APT 4", address_x),
                (_row("223-456-789", "", "456 OAK AVE", "500.00", "2023"), 0),
            ],
            [
                (HEADER, 0),
                (_row("333-456-789", "ACME LLC", "789 PINE RD", "750.25", "2022"), 0),
                (_row("123-45-6789", "BAD ROW", "9 BAD ST", "1.00", "2024"), 0),
                ("2024-01-01", 0),
                ("951-555-1234", 0),
                ("Total parcels: 4", 0),
            ],
        ],
    )

    result = PdfListScraper(_config(pdf_path)).run()

    assert result.status == "partial"
    assert result.source_file == "fake_tax_list.pdf"
    assert result.file_hash
    assert result.skipped_count == 1
    assert len(result.records) == 3

    first = next(r for r in result.records if r.case_or_parcel_number == "123456789")
    assert first.owner_name == "JOHN DOE"
    assert first.address == "123 MAIN ST APT 4"
    assert first.amount == 1000.00
    assert first.raw["tax_year"] == 2024
    assert len(first.raw["lines"]) == 2
    assert "APT 4" in first.raw["line"]

    missing_owner = next(
        r for r in result.records if r.case_or_parcel_number == "223456789"
    )
    assert missing_owner.owner_name == ""

    warnings = "\n".join(result.warnings)
    assert "Page 1: parsed 2 parcel row(s)." in warnings
    assert "Page 2: parsed 1 parcel row(s)." in warnings
    assert "PDF states 4 record(s); parsed 3." in warnings
    assert "page 2, line " in warnings
    assert "token '123-45-6789'" in warnings
    assert "2024-01-01" not in warnings
    assert "951-555-1234" not in warnings
    assert "Partial run: 1/4" in warnings
    assert "JOHN DOE" not in warnings
    assert "123 MAIN ST" not in warnings


def test_pdf_list_multiple_stated_totals_warns_and_falls_back(tmp_path: Path) -> None:
    pdf_path = _make_pdf(
        tmp_path / "two_totals.pdf",
        [
            [
                (HEADER, 0),
                (_row("123-456-789", "JOHN DOE", "123 MAIN ST", "1000.00", "2024"), 0),
                ("Total parcels: 1", 0),
                ("Total parcels: 5", 0),
            ]
        ],
    )

    result = PdfListScraper(_config(pdf_path)).run()

    warnings = "\n".join(result.warnings)
    assert result.status == "success"
    assert len(result.records) == 1
    assert "Found 2 stated total lines" in warnings
    assert "PDF states" not in warnings


def test_pdf_list_text_pdf_with_zero_parcels_fails(tmp_path: Path) -> None:
    pdf_path = _make_pdf(
        tmp_path / "zero_parcels.pdf",
        [[(HEADER, 0), ("Total parcels: 0", 0)]],
    )

    result = PdfListScraper(_config(pdf_path)).run()

    assert result.status == "failed"
    assert "zero parcel rows" in (result.error or "")
    assert result.records == []


def test_pdf_inspect_masks_owner_and_address(
    tmp_path: Path, capsys: Any
) -> None:
    pdf_path = _make_pdf(
        tmp_path / "inspect.pdf",
        [
            [
                (HEADER, 0),
                (_row("123-456-789", "JOHN DOE", "123 MAIN ST", "1000.00", "2024"), 0),
            ]
        ],
    )

    exit_code = cmd_pdf_inspect(str(pdf_path))
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "JOHN DOE" not in output
    assert "123 MAIN ST" not in output
    assert "J*** D***" in output
    assert "123 M*** ST" in output


def test_pdf_list_merges_duplicate_parcels_to_one_record(tmp_path: Path) -> None:
    pdf_path = _make_pdf(
        tmp_path / "duplicate.pdf",
        [
            [
                (HEADER, 0),
                (_row("123-456-789", "", "123 MAIN ST", "1000.00", "2024"), 0),
                (_row("123-456-789", "JANE DOE", "123 MAIN ST", "", "2023"), 0),
                ("Total parcels: 2", 0),
            ]
        ],
    )

    result = PdfListScraper(_config(pdf_path)).run()

    assert result.status == "success"
    assert len(result.records) == 1
    record = result.records[0]
    assert record.owner_name == "JANE DOE"
    assert record.amount == 1000.00
    assert len(record.raw["lines"]) == 2


def test_pdf_list_scanned_pdf_needs_manual_attention(tmp_path: Path) -> None:
    pdf_path = _make_pdf(tmp_path / "blank.pdf", [[]])

    result = PdfListScraper(_config(pdf_path)).run()

    assert result.status == "needs_manual_attention"
    assert "OCR is not enabled" in (result.error or "")


def test_pdf_list_missing_file_fails_cleanly(tmp_path: Path) -> None:
    result = PdfListScraper(_config(tmp_path / "missing.pdf")).run()

    assert result.status == "failed"
    assert "not found" in (result.error or "").lower()


def test_pdf_list_downloads_url_into_data_dir(
    tmp_path: Path, monkeypatch: Any
) -> None:
    source_pdf = _make_pdf(
        tmp_path / "source.pdf",
        [
            [
                (HEADER, 0),
                (_row("123-456-789", "JOHN DOE", "123 MAIN ST", "1000.00", "2024"), 0),
                ("Total parcels: 1", 0),
            ]
        ],
    )
    pdf_bytes = source_pdf.read_bytes()
    data_dir = tmp_path / "data"
    monkeypatch.setattr(pdf_list, "DATA_DIR", data_dir)

    class FakeResponse:
        content = pdf_bytes

    monkeypatch.setattr(
        pdf_list, "fetch_with_backoff", lambda url, **kwargs: FakeResponse()
    )

    result = PdfListScraper(_config(url="https://example.gov/list.pdf")).run()

    assert result.status == "success"
    assert (data_dir / "list.pdf").exists()
    assert result.records[0].source_url == "https://example.gov/list.pdf"
