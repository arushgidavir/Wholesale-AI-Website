# Scrapers

County-driven distressed-property scraper framework (Python + Playwright).

## Setup

```bash
python3 -m venv scrapers/.venv
source scrapers/.venv/bin/activate
pip install -r scrapers/requirements.txt
playwright install chromium
```

## Environment Variables

Set these server-side only (never in the Next.js browser app, never committed):

- `SUPABASE_URL` (or `NEXT_PUBLIC_SUPABASE_URL`)
- `SUPABASE_SERVICE_ROLE_KEY` — required for upserting `distress_records` and logging `scrape_runs`
- `SEARCH_API_KEY` — Brave Search API key (set in `scrapers/.env` or environment) for `python -m scrapers discover`
- For counties with `requires_login: true`, set `<credential_env_prefix>_USERNAME` and `<credential_env_prefix>_PASSWORD`

## CLI Usage

Run from the repository root:

```bash
# List all configured counties
python -m scrapers list

# Discover official sources for a county and generate a draft YAML (active: false)
python -m scrapers discover --county "Riverside" --state CA

# Or skip search and inspect a manual list of seed URLs (one per line)
python -m scrapers discover --county "Riverside" --state CA --urls urls.txt

# Run a single county
python -m scrapers run --county "Example County"

# Run all active counties
python -m scrapers run --all-active

# Dry run (fetch/parse/normalize/dedupe without writing to Supabase)
python -m scrapers run --county "Example County" --dry-run
```

## Adding a New County

1. Create a YAML file in `scrapers/counties/<county_slug>.yaml` with:
   - `name`, `state`, `fips_code`
   - `platform`: `csv_download`, `tyler_odyssey`, `pdf_list`, or `custom`
   - `base_url`
   - `requires_login` (`true` / `false`) and `credential_env_prefix`
   - `data_types`: list of `probate`, `tax_delinquent`, `foreclosure`
   - `schedule`, `active` (`true` / `false`), `notes`
2. If the county uses a new platform, implement a `BaseScraper` subclass in `scrapers/platforms/` and register it with `@register_scraper("<platform>")`.
3. Add a unit test with a saved sample fixture in `scrapers/tests/`.

## Running Tests

```bash
scrapers/.venv/bin/pytest scrapers/tests
```
