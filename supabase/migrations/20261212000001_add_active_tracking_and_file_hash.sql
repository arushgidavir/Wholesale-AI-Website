-- Track active/inactive delinquent records and source file hashes
alter table public.distress_records
  add column if not exists last_seen_at timestamptz not null default now(),
  add column if not exists is_active boolean not null default true;

create index if not exists idx_distress_records_active
  on public.distress_records (source_county, record_type, is_active);

alter table public.scrape_runs
  add column if not exists source_file text,
  add column if not exists file_hash text;

create index if not exists idx_scrape_runs_file_hash
  on public.scrape_runs (county, file_hash);
