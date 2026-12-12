-- County parcel/owner master table
create table if not exists public.parcels (
  id uuid primary key default gen_random_uuid(),
  county_fips text not null,
  state text not null,
  parcel_number text not null,
  situs_address text not null default '',
  situs_address_normalized text not null default '',
  city text not null default '',
  zip text not null default '',
  owner_name text not null default '',
  owner_name_normalized text not null default '',
  owner_is_entity boolean not null default false,
  owner_has_estate_indicator boolean not null default false,
  mailing_address text not null default '',
  mailing_address_normalized text not null default '',
  is_absentee_owner boolean not null default false,
  assessed_value numeric,
  lat double precision,
  lng double precision,
  source_url text not null default '',
  raw jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  constraint parcels_county_parcel_unique unique (county_fips, parcel_number)
);

create index if not exists idx_parcels_county_fips
  on public.parcels (county_fips);

create index if not exists idx_parcels_situs_norm
  on public.parcels (situs_address_normalized);

create index if not exists idx_parcels_owner_norm
  on public.parcels (owner_name_normalized);

create index if not exists idx_parcels_mailing_norm
  on public.parcels (mailing_address_normalized);

alter table public.parcels enable row level security;

create policy "Authenticated users can read parcels"
  on public.parcels
  for select
  to authenticated
  using (true);

-- Matches linking distress_records to parcels
create table if not exists public.record_matches (
  id uuid primary key default gen_random_uuid(),
  distress_record_id uuid not null references public.distress_records (id) on delete cascade,
  parcel_id uuid not null references public.parcels (id) on delete cascade,
  match_method text not null check (
    match_method in ('parcel_number', 'address', 'owner_name', 'estate_of')
  ),
  confidence numeric not null check (confidence >= 0 and confidence <= 1),
  status text not null check (
    status in ('auto', 'needs_review', 'confirmed', 'rejected')
  ),
  created_at timestamptz not null default now(),
  constraint record_matches_unique_pair unique (distress_record_id, parcel_id)
);

create index if not exists idx_record_matches_status
  on public.record_matches (status);

create index if not exists idx_record_matches_confidence
  on public.record_matches (confidence asc);

alter table public.record_matches enable row level security;

create policy "Authenticated users can read record_matches"
  on public.record_matches
  for select
  to authenticated
  using (true);
