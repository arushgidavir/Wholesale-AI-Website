-- Distress property records collected by county scrapers
create table if not exists public.distress_records (
  id uuid primary key default gen_random_uuid(),
  source_county text not null,
  record_type text not null,
  case_or_parcel_number text not null,
  owner_name text not null default '',
  party_role text not null default 'owner',
  address text not null default '',
  filing_date date,
  amount numeric,
  status text,
  raw jsonb not null default '{}'::jsonb,
  source_url text not null,
  scraped_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  constraint distress_records_unique_key unique (
    source_county,
    record_type,
    case_or_parcel_number,
    party_role,
    owner_name
  )
);

create index if not exists idx_distress_records_county
  on public.distress_records (source_county);

create index if not exists idx_distress_records_type
  on public.distress_records (record_type);

alter table public.distress_records enable row level security;

-- Authenticated users can read distress_records; writes are performed server-side via service_role
create policy "Authenticated users can read distress_records"
  on public.distress_records
  for select
  to authenticated
  using (true);

-- Scraper execution audit log
create table if not exists public.scrape_runs (
  id uuid primary key default gen_random_uuid(),
  county text not null,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  status text not null check (
    status in (
      'success',
      'partial',
      'failed',
      'needs_manual_attention',
      'skipped_robots'
    )
  ),
  records_found integer not null default 0,
  records_new integer not null default 0,
  warnings jsonb not null default '[]'::jsonb,
  error text
);

create index if not exists idx_scrape_runs_county_started
  on public.scrape_runs (county, started_at desc);

alter table public.scrape_runs enable row level security;

create policy "Authenticated users can read scrape_runs"
  on public.scrape_runs
  for select
  to authenticated
  using (true);
