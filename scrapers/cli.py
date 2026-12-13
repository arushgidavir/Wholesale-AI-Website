from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from scrapers.db import get_supabase_client
from scrapers.discover import discover_county, normalize_state, write_draft_yaml
from scrapers.env import SCRAPERS_ENV_PATH, load_scrapers_env
from scrapers.matching import generate_match_report, match_county
from scrapers.models import CountyConfig, CountyConfigError
from scrapers.parcels.importer import import_parcels_for_county
from scrapers.pipeline import (
    COUNTIES_DIR,
    find_county,
    iter_county_config_paths,
    load_counties,
    run_county,
)
from scrapers.platforms.local_csv import mask_address, mask_owner_name
from scrapers.platforms.pdf_list import PdfListScraper
from scrapers.search import SearchProviderError

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_ENV_VARS = ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")
OPTIONAL_ENV_VARS = ("SEARCH_API_KEY",)


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def cmd_list() -> int:
    counties = load_counties()
    if not counties:
        print("No county configs found in scrapers/counties/.")
        return 0
    for c in counties:
        status = "active" if c.active else "inactive"
        types = ", ".join(c.data_types) or "none"
        print(f"- {c.name}, {c.state} [{c.platform}] ({status}) | types: {types}")
    return 0


def cmd_parcels_import(county_name: str, *, dry_run: bool = False) -> int:
    try:
        target = find_county(county_name)
    except CountyConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if target is None:
        print(f"County not found: {county_name}", file=sys.stderr)
        return 1
    count = import_parcels_for_county(
        target,
        dry_run=dry_run,
        progress_callback=lambda n: print(f"  ...upserted {n} parcels"),
    )
    print(f"{target.name}: imported {count} parcel(s) (dry_run={dry_run}).")
    return 0


def cmd_match(county_name: str | None, *, report: bool = False, dry_run: bool = False) -> int:
    if report:
        rep = generate_match_report()
        print(f"Total matches: {rep['total']}")
        print(f"By method: {rep['by_method']}")
        print(f"By status: {rep['by_status']}")
        print(f"Leads with address but no owner: {rep['needs_owner']}")
        print("Lowest 20 confidence matches:")
        for m in rep["lowest_20"]:
            print(
                f"  - id={m['id']} method={m['match_method']} "
                f"conf={m['confidence']} status={m['status']}"
            )
        return 0

    if not county_name:
        print("Either --county or --report is required.", file=sys.stderr)
        return 1

    try:
        target = find_county(county_name)
    except CountyConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if target is None:
        print(f"County not found: {county_name}", file=sys.stderr)
        return 1
    count = match_county(target, dry_run=dry_run)
    print(f"{target.name}: created/updated {count} match(es) (dry_run={dry_run}).")
    return 0


def cmd_run_county(
    county_name: str, *, dry_run: bool = False, force: bool = False
) -> int:
    try:
        target = find_county(county_name)
    except CountyConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if target is None:
        print(f"County not found: {county_name}", file=sys.stderr)
        return 1
    result = run_county(target, dry_run=dry_run, force=force)
    print(
        f"{result.county}: status={result.status}, records={len(result.records)}, "
        f"skipped={result.skipped_count}"
        + (f", error={result.error}" if result.error else "")
    )
    if dry_run and result.records:
        print("Sample records (owner names masked):")
        for rec in result.records[:3]:
            print(
                f"  - pin={rec.case_or_parcel_number} | owner={mask_owner_name(rec.owner_name)} "
                f"| amount={rec.amount} | status={rec.status} | filing_date={rec.filing_date}"
            )
    return 0 if result.status == "success" else 1


def cmd_pdf_inspect(file_path: str) -> int:
    path = Path(file_path)
    if not path.exists():
        print(f"PDF file not found: {file_path}", file=sys.stderr)
        return 1

    config = CountyConfig(
        name="PDF Inspect",
        state="",
        fips_code="",
        platform="pdf_list",
        data_types=["tax_defaulted_power_to_sell"],
        raw={"file_path": str(path)},
    )
    result = PdfListScraper(config).run()

    print(f"PDF: {path.name}")
    print(f"Status: {result.status}")
    if result.error:
        print(f"Error: {result.error}")
    for warning in result.warnings:
        print(f"Warning: {warning}")
    print(f"Records: {len(result.records)}")
    if result.records:
        print("Sample records (owner and address masked):")
        for record in result.records[:5]:
            tax_year = (record.raw or {}).get("tax_year")
            print(
                f"  - pin={record.case_or_parcel_number} "
                f"| owner={mask_owner_name(record.owner_name)} "
                f"| address={mask_address(record.address)} "
                f"| amount={record.amount} | tax_year={tax_year}"
            )
    return 0 if result.status in {"success", "partial"} else 1


def cmd_run_all_active(*, dry_run: bool = False, force: bool = False) -> int:
    counties = [c for c in load_counties() if c.active]
    if not counties:
        print("No active counties configured.")
        return 0

    exit_code = 0
    for c in counties:
        result = run_county(c, dry_run=dry_run, force=force)
        print(
            f"{result.county}: status={result.status}, records={len(result.records)}"
            + (f", error={result.error}" if result.error else "")
        )
        if result.status == "failed":
            exit_code = 1
    return exit_code


def cmd_discover(
    county_name: str,
    state: str,
    *,
    urls_file: str | None = None,
    refresh: bool = False,
) -> int:
    try:
        state_abbr = normalize_state(state)
        seed_urls: list[str] | None = None
        if urls_file:
            path = Path(urls_file)
            if not path.exists():
                print(f"URLs file not found: {urls_file}", file=sys.stderr)
                return 1
            seed_urls = path.read_text(encoding="utf-8").splitlines()
            print(f"Inspecting {len(seed_urls)} seed URL(s) for {county_name}, {state_abbr}...")
        else:
            print(f"Discovering official sources for {county_name}, {state_abbr}...")

        result = discover_county(
            county_name, state_abbr, seed_urls=seed_urls, refresh=refresh
        )
    except (SearchProviderError, ValueError) as exc:
        print(f"Discovery failed: {exc}", file=sys.stderr)
        return 1

    draft_path = write_draft_yaml(
        county_name,
        state_abbr,
        result.candidates,
        needs_manual_review=result.needs_manual_review,
    )
    print(f"Search queries used: {result.queries_used}")
    if not result.candidates:
        print(
            f"Found 0 official candidates for {county_name}, {state_abbr}. "
            f"Draft with TODO placeholders saved to: {draft_path}"
        )
        return 0

    print(
        f"Found {len(result.candidates)} official candidate(s). Draft saved to: {draft_path}"
    )
    for c in result.candidates:
        flag_note = f" | FLAGS: {', '.join(c.flags)}" if c.flags else ""
        print(
            f"  - [{c.data_type}] {c.url} (platform={c.platform_guess}, "
            f"login={c.requires_login}, confidence={c.confidence}{flag_note})"
        )
    return 0


def _print_check(ok: bool, label: str, detail: str = "") -> None:
    line = f"[{'PASS' if ok else 'FAIL'}] {label}"
    if detail:
        line += f": {detail}"
    print(line)


def _is_git_ignored(path: Path, repo_root: Path) -> bool:
    try:
        relative = path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        return False
    candidates = [str(relative)]
    if path.is_dir() or not path.suffix:
        # A trailing slash is needed for directory-only patterns when the dir
        # does not exist yet (e.g. "scrapers/data/").
        candidates.append(f"{relative}/")
    for candidate in candidates:
        try:
            result = subprocess.run(
                ["git", "-C", str(repo_root), "check-ignore", "-q", "--", candidate],
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if result.returncode == 0:
            return True
    return False


def _supabase_url_is_set() -> bool:
    return bool(
        os.environ.get("SUPABASE_URL")
        or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    )


def cmd_doctor(
    *,
    env_path: Path = SCRAPERS_ENV_PATH,
    counties_dir: Path = COUNTIES_DIR,
    repo_root: Path = REPO_ROOT,
    client_factory: Callable[[], Any] = get_supabase_client,
) -> int:
    """Run environment/config checks without ever printing secret values."""
    load_scrapers_env(env_path)
    failures = 0

    def check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal failures
        if not ok:
            failures += 1
        _print_check(ok, label, detail)

    print("Scraper environment check")
    print("")

    if env_path.exists():
        check(True, f"{env_path} exists")
    else:
        check(
            False,
            f"{env_path} exists",
            "copy scrapers/.env.example to scrapers/.env",
        )

    for name in REQUIRED_ENV_VARS:
        if name == "SUPABASE_URL":
            is_set = _supabase_url_is_set()
        else:
            is_set = bool(os.environ.get(name))
        check(is_set, f"{name} is set", "" if is_set else "empty or missing")

    for name in OPTIONAL_ENV_VARS:
        is_set = bool(os.environ.get(name))
        print(f"[{'PASS' if is_set else 'SKIP'}] {name} is {'set' if is_set else 'empty (optional)'}")

    if all(
        _supabase_url_is_set() if name == "SUPABASE_URL" else bool(os.environ.get(name))
        for name in REQUIRED_ENV_VARS
    ):
        httpx_logger = logging.getLogger("httpx")
        previous_level = httpx_logger.level
        httpx_logger.setLevel(logging.WARNING)
        try:
            client = client_factory()
            client.table("scrape_runs").select("id").limit(1).execute()
        except Exception as exc:  # noqa: BLE001 - report type only, never secrets
            check(False, "Supabase connection: harmless read failed", type(exc).__name__)
        else:
            check(True, "Supabase connection: harmless read succeeded")
        finally:
            httpx_logger.setLevel(previous_level)
    else:
        check(False, "Supabase connection: harmless read skipped", "required variables missing")

    config_paths = iter_county_config_paths(counties_dir)
    if not config_paths:
        check(False, f"County configs in {counties_dir}", "none found")
    else:
        loaded = 0
        for path in config_paths:
            try:
                config = CountyConfig.from_yaml(path)
            except Exception as exc:  # noqa: BLE001 - report each bad file
                check(False, f"county config {path.name} loads", str(exc))
            else:
                loaded += 1
                print(f"[PASS] county config {path.name} loads ({config.name}, {config.state})")
        if loaded == len(config_paths):
            print(f"[PASS] all {loaded} county config(s) loaded")
        else:
            print(f"[FAIL] {len(config_paths) - loaded} of {len(config_paths)} county config(s) failed")

    for label, path in (
        ("scrapers/.env", SCRAPERS_ENV_PATH),
        ("scrapers/data/", repo_root / "scrapers" / "data"),
    ):
        ignored = _is_git_ignored(path, repo_root)
        check(ignored, f"{label} is git-ignored", "" if ignored else "not ignored by git")

    print("")
    if failures:
        print(f"{failures} check(s) failed.")
        return 1
    print("All checks passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_scrapers_env()
    parser = argparse.ArgumentParser(
        prog="python -m scrapers",
        description="County-driven distressed-property scraper CLI",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logs")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List configured counties")
    sub.add_parser("doctor", help="Check environment, Supabase, and county configs")

    run_parser = sub.add_parser("run", help="Run scrapers")
    group = run_parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--county", help="Run a specific county by name")
    group.add_argument(
        "--all-active", action="store_true", help="Run all active counties"
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run fetch/parse/normalize/dedupe without writing to Supabase",
    )
    run_parser.add_argument(
        "--force",
        action="store_true",
        help="Re-import even if the source file hash matches a previous run",
    )

    discover_parser = sub.add_parser(
        "discover", help="Discover official county sources and generate a draft YAML"
    )
    discover_parser.add_argument("--county", required=True, help="County name")
    discover_parser.add_argument(
        "--state", required=True, help="State name or 2-letter abbreviation"
    )
    discover_parser.add_argument(
        "--urls",
        dest="urls_file",
        help="Optional path to a file of seed URLs (one per line) to skip search",
    )
    discover_parser.add_argument(
        "--refresh",
        action="store_true",
        help="Bypass the 7-day search cache and re-query the search API",
    )

    parcels_parser = sub.add_parser("parcels", help="Parcel/owner data commands")
    parcels_sub = parcels_parser.add_subparsers(dest="parcels_command", required=True)
    parcels_import = parcels_sub.add_parser("import", help="Import county parcels")
    parcels_import.add_argument("--county", required=True, help="County name")
    parcels_import.add_argument("--dry-run", action="store_true", help="Skip DB upsert")

    match_parser = sub.add_parser("match", help="Match distress records to parcels")
    match_group = match_parser.add_mutually_exclusive_group(required=True)
    match_group.add_argument("--county", help="County name to match")
    match_group.add_argument("--report", action="store_true", help="Print match report")
    match_parser.add_argument("--dry-run", action="store_true", help="Skip DB upsert")

    pdf_parser = sub.add_parser("pdf", help="PDF list tools")
    pdf_sub = pdf_parser.add_subparsers(dest="pdf_command", required=True)
    pdf_inspect = pdf_sub.add_parser(
        "inspect", help="Inspect a PDF list with names and addresses masked"
    )
    pdf_inspect.add_argument("--file", required=True, help="Path to the PDF file")

    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    if args.command == "list":
        return cmd_list()
    if args.command == "doctor":
        return cmd_doctor()
    if args.command == "discover":
        return cmd_discover(
            args.county,
            args.state,
            urls_file=args.urls_file,
            refresh=args.refresh,
        )
    if args.command == "parcels" and args.parcels_command == "import":
        return cmd_parcels_import(args.county, dry_run=args.dry_run)
    if args.command == "match":
        return cmd_match(args.county, report=args.report, dry_run=args.dry_run)
    if args.command == "pdf" and args.pdf_command == "inspect":
        return cmd_pdf_inspect(args.file)
    if args.command == "run":
        if args.all_active:
            return cmd_run_all_active(dry_run=args.dry_run, force=args.force)
        return cmd_run_county(args.county, dry_run=args.dry_run, force=args.force)
    return 1
