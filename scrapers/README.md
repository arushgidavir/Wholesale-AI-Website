# Scrapers

County-driven distressed-property scraper framework (Python + Playwright).

## Setup

```bash
python3 -m venv scrapers/.venv
source scrapers/.venv/bin/activate
pip install -r scrapers/requirements.txt
playwright install chromium

# For tests/development (adds the pinned fake-PDF generator)
pip install -r scrapers/requirements-dev.txt
```

## Environment Variables

Set these server-side only (never in the Next.js browser app, never committed):

- `SUPABASE_URL` (or `NEXT_PUBLIC_SUPABASE_URL`)
- `SUPABASE_SERVICE_ROLE_KEY` — required for upserting `distress_records` and logging `scrape_runs`
- `SEARCH_API_KEY` — Brave Search API key (set in `scrapers/.env` or environment) for `python -m scrapers discover`
- For counties with `requires_login: true`, set `<credential_env_prefix>_USERNAME` and `<credential_env_prefix>_PASSWORD`

Copy `scrapers/.env.example` to `scrapers/.env`. The scraper CLI loads `scrapers/.env`
automatically at startup without overriding variables already set in your shell.
Values may be quoted, unquoted, or followed by trailing spaces; blank values are kept
as empty. Run `python -m scrapers doctor` to verify the setup.

## CLI Usage

Run from the repository root:

```bash
# List all configured counties
python -m scrapers list

# Check .env, Supabase connectivity, county configs, and gitignore rules
python -m scrapers doctor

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

# Force re-import even if file hash matches a previous run
python -m scrapers run --county riverside_ca --force

# Import county parcel/owner data
python -m scrapers parcels import --county "Example County"

# Match distress records to parcels and view report
python -m scrapers match --county "Example County"
python -m scrapers match --report

# Inspect a PDF list without printing full names or addresses
python -m scrapers pdf inspect --file scrapers/data/riverside_tax_defaulted_pdf_list.pdf
```

## PDF List Sources

The `pdf_list` platform reads a tax-defaulted PDF from a local `file_path` in
`scrapers/data/` (git-ignored) or downloads a public `url` into that directory.
When both are present, the local file wins. Downloads use robots.txt checks,
rate limiting, a clear User-Agent, and backoff.

```yaml
platform: pdf_list
file_path: scrapers/data/riverside_tax_defaulted_pdf_list.pdf
# url: https://example.gov/tax-defaulted-list.pdf   # optional if no local file
pdf_layout:
  record_type: tax_defaulted_power_to_sell
  parcel_number_regex: '\b\d{3}-\d{3}-\d{3}\b'
  candidate_parcel_regex: '\b\d{2,4}[- ]\d{2,4}[- ]\d{2,4}\b'
  columns:
    fields: [parcel_number, owner_name, address, amount, tax_year]
    separator: '\s{2,}'
  header_keywords: [APN, OWNER, ADDRESS, AMOUNT, YEAR]
  stated_total_regex: '(?i)total[^0-9]{0,20}(\d{1,6})'
  has_owner_name: true
  has_amount: true
  default_tax_year: 2025
```

The scraper handles repeated headers and page breaks, appends wrapped lines,
reports malformed parcel-like lines without printing names or row contents, and
compares per-page/total parsed counts to any stated PDF total. Scanned PDFs
return `needs_manual_attention` with an "OCR is not enabled" message.

If more than 2% of expected rows fail, the run is marked `partial`: valid rows
are still upserted, but missing records are not deactivated. `--dry-run` previews
owner names masked.

## Adding a County's Parcel Source

Add a `parcels` section to the county's YAML in `scrapers/counties/<county>.yaml`:

```yaml
parcels:
  source_type: csv # csv | socrata | arcgis_rest | geojson (stub)
  url: https://example.gov/parcels.csv
  field_map:
    parcel_number: APN
    situs_address: SITUS_ADDR
    city: SITUS_CITY
    zip: SITUS_ZIP
    owner_name: OWNER_NAME
    mailing_address: MAIL_ADDR
    assessed_value: TOTAL_VAL
```

For a free ArcGIS parcel layer, use `source_type: arcgis_rest`, set `url` to the
verified FeatureServer/MapServer query endpoint, and map the layer's field names
in `field_map` (including `lat` and `lng` if the layer stores coordinates as
attributes). Missing owner names are valid and stored as `NULL`.

## Adding a New County

1. Create a YAML file in `scrapers/counties/<county_slug>.yaml` with:
   - `name`, `state`, `fips_code`
   - `platform`: `local_csv`, `csv_download`, `pdf_list`, `tyler_odyssey`, or `custom`
   - `base_url` — required for URL-based platforms; optional for `local_csv`,
     `pdf_list`, or any config that reads a local `file_path`
   - `requires_login` (`true` / `false`) and `credential_env_prefix`
   - `data_types`: list of `probate`, `tax_delinquent`, `tax_defaulted_power_to_sell`, `foreclosure`
   - `schedule`, `active` (`true` / `false`), `notes`
2. If the county uses a new platform, implement a `BaseScraper` subclass in `scrapers/platforms/` and register it with `@register_scraper("<platform>")`.
3. Add a unit test with a saved sample fixture in `scrapers/tests/`.

Draft configs generated by `discover` live in `scrapers/counties/drafts/` and are
never loaded as real counties. Move a reviewed draft into `scrapers/counties/` and
set `active: true` when it is ready. `load_counties()` skips and warns about an
invalid config file instead of blocking other counties; commands that target a
specific broken county still fail with an error naming the file and missing field.

## Running Tests

```bash
scrapers/.venv/bin/python -m pytest scrapers/tests
```
