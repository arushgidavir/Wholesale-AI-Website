# CLAUDE.md

## Project Description

Web platform for a real estate wholesaling business. It will eventually find distressed-property leads (tax delinquent, pre-foreclosure, probate) from county and provider data, manage those leads in a light CRM, show a dashboard of properties under contract, and include an ads manager.

## Tech Stack

- **Frontend / App**: Next.js (App Router), TypeScript, Tailwind CSS
- **Backend / Auth / Database**: Supabase
- **Hosting**: Vercel
- **Maps**: Mapbox
- **Scrapers (planned)**: Python 3.11+ with Playwright (in `/scrapers`); GitHub Actions uses 3.11

## Conventions

- Never hardcode or commit secrets (`.env.local`, `.env*`, and `scrapers/.sessions/` must stay in `.gitignore`).
- Never expose any Supabase service role key to the browser (use `SUPABASE_SERVICE_ROLE_KEY` only in server-side `/scrapers`).
- Commit after each working step with clear commit messages.
- Ask before adding major dependencies.
- Write tests for scrapers (with saved sample fixtures).
- Respectful scraping: check `robots.txt`, rate-limit requests, identify with a clear `User-Agent`, retry with backoff, and never bypass CAPTCHAs or MFA prompts (stop and mark `needs_manual_attention`).

## Current Status

- **Phase 0 (Project setup and foundation)**: Complete.
  - Next.js App Router + TypeScript + Tailwind CSS scaffolded.
  - Supabase email/password auth + session middleware configured.
  - Routes `/`, `/login`, `/dashboard` implemented.
  - Initial `profiles` migration and `.env.local` configured.
- **Scraper Framework (`/scrapers`)**: Foundation complete.
  - Config-driven county YAML loader (`scrapers/counties/`), `BaseScraper`, platform registry, `csv_download` scraper, and stubs (`tyler_odyssey`, `custom`).
  - Pipeline (`fetch -> parse -> normalize -> dedupe -> upsert`) and Supabase migration for `distress_records` and `scrape_runs`.
  - CLI (`list`, `doctor`, `discover` via Brave Search API or `--urls`, `run --county`, `run --all-active`, `parcels import`, `match`) and unit tests.
  - `local_csv` platform + streaming parcel importer for county CSVs in `scrapers/data/` (git-ignored).
  - `pdf_list` platform using `pdfplumber` for tax-defaulted PDFs: local `file_path` or public `url`, repeated headers/page breaks/wrapped lines, per-page and stated-total validation, malformed-line reporting without PII, scanned-PDF `needs_manual_attention`, and `partial` runs that upsert valid rows without deactivating missing records.
  - `base_url` is optional for `local_csv`, `pdf_list`, and configs with a local `file_path`; invalid configs are skipped with a warning when listing/running all counties, while a targeted broken county fails with the file name and missing field.
  - `parcels.owner_name` is nullable for free feeds that omit owners. APN matching normalizes both sides, and `match --report` counts addressed leads with no owner.
  - `scrapers/.env` is loaded automatically at CLI startup (without overriding shell variables). `python -m scrapers doctor` checks env var presence by name only, Supabase connectivity, county configs, and gitignore rules without printing secrets.
  - `scrapers/counties/drafts/` is never loaded as real counties.
  - `socrata` platform reads official SODA datasets with pagination, column selection, and multi-year parcel aggregation shared with `local_csv`.
  - Sonoma County (`scrapers/counties/sonoma_ca.yaml`, Socrata dataset `bp8v-uax7`) is configured but `active: false` pending live dry-run review. It filters `redeemed_date IS NULL`, leaving 6,915 delinquent rows / 4,405 APNs from 9,788 total rows.
  - Runs that are more than 30% below the latest successful record count are marked `partial`, upsert valid rows, skip deactivation, and exit non-zero.
  - `.github/workflows/scrape-sonoma.yml` runs Sonoma daily at 14:00 UTC using encrypted `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` secrets.
  - `--dry-run` prints counts only (records, skipped, duplicates) and never prints owner names or addresses.
