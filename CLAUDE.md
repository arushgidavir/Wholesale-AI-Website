# CLAUDE.md

## Project Description

Web platform for a real estate wholesaling business. It will eventually find distressed-property leads (tax delinquent, pre-foreclosure, probate) from county and provider data, manage those leads in a light CRM, show a dashboard of properties under contract, and include an ads manager.

## Tech Stack

- **Frontend / App**: Next.js (App Router), TypeScript, Tailwind CSS
- **Backend / Auth / Database**: Supabase
- **Hosting**: Vercel
- **Maps**: Mapbox
- **Scrapers (planned)**: Python + Playwright (in `/scrapers`)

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
  - Config-driven county YAML loader (`scrapers/counties/`), `BaseScraper`, platform registry, `csv_download` scraper, and stubs (`tyler_odyssey`, `pdf_list`, `custom`).
  - Pipeline (`fetch -> parse -> normalize -> dedupe -> upsert`) and Supabase migration for `distress_records` and `scrape_runs`.
  - CLI (`list`, `discover` via Brave Search API or `--urls`, `run --county`, `run --all-active`, `parcels import`, `match`) and unit tests.
  - Parcel/owner import adapters, address/owner normalization, and `rapidfuzz` matching engine (`parcels` and `record_matches` tables).
