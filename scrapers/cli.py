from __future__ import annotations

import argparse
import logging
import sys

from scrapers.discover import discover_county, write_draft_yaml
from scrapers.pipeline import load_counties, run_county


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


def cmd_run_county(county_name: str, *, dry_run: bool = False) -> int:
    counties = load_counties()
    target = next(
        (c for c in counties if c.name.lower() == county_name.strip().lower()),
        None,
    )
    if target is None:
        print(f"County not found: {county_name}", file=sys.stderr)
        return 1
    result = run_county(target, dry_run=dry_run)
    print(
        f"{result.county}: status={result.status}, records={len(result.records)}"
        + (f", error={result.error}" if result.error else "")
    )
    return 0 if result.status == "success" else 1


def cmd_run_all_active(*, dry_run: bool = False) -> int:
    counties = [c for c in load_counties() if c.active]
    if not counties:
        print("No active counties configured.")
        return 0
    exit_code = 0
    for c in counties:
        result = run_county(c, dry_run=dry_run)
        print(
            f"{result.county}: status={result.status}, records={len(result.records)}"
            + (f", error={result.error}" if result.error else "")
        )
        if result.status == "failed":
            exit_code = 1
    return exit_code


def cmd_discover(county_name: str, state: str) -> int:
    print(f"Discovering official sources for {county_name}, {state.upper()}...")
    candidates = discover_county(county_name, state)
    draft_path = write_draft_yaml(county_name, state, candidates)
    print(f"Found {len(candidates)} official candidate(s). Draft saved to: {draft_path}")
    for c in candidates:
        flag_note = f" | FLAGS: {', '.join(c.flags)}" if c.flags else ""
        print(
            f"  - [{c.data_type}] {c.url} (platform={c.platform_guess}, "
            f"login={c.requires_login}, confidence={c.confidence}{flag_note})"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scrapers",
        description="County-driven distressed-property scraper CLI",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logs")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List configured counties")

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

    discover_parser = sub.add_parser(
        "discover", help="Discover official county sources and generate a draft YAML"
    )
    discover_parser.add_argument("--county", required=True, help="County name")
    discover_parser.add_argument("--state", required=True, help="2-letter state code")

    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    if args.command == "list":
        return cmd_list()
    if args.command == "discover":
        return cmd_discover(args.county, args.state)
    if args.command == "run":
        if args.all_active:
            return cmd_run_all_active(dry_run=args.dry_run)
        return cmd_run_county(args.county, dry_run=args.dry_run)
    return 1
