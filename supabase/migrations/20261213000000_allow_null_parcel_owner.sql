-- Owner names are not always present in free county parcel feeds.
-- Missing owners are valid data, not scrape errors.
alter table public.parcels
  alter column owner_name drop not null;
