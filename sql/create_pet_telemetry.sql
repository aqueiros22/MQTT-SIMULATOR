create table if not exists public.pet_telemetry (
  id bigint generated always as identity primary key,
  received_at timestamptz not null default now(),
  topic text not null,
  pet_id text not null,
  species text not null check (species in ('dog', 'cat')),
  state text,
  age_years int,
  weight_kg numeric,
  heart_rate_bpm int,
  temperature_c numeric,
  activity_level numeric,
  source_timestamp bigint,
  payload jsonb not null
);

create index if not exists idx_pet_telemetry_received_at on public.pet_telemetry(received_at desc);
create index if not exists idx_pet_telemetry_pet_id on public.pet_telemetry(pet_id);
create index if not exists idx_pet_telemetry_species on public.pet_telemetry(species);