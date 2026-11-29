-- JobPilot user-owned data. Apply in Supabase SQL editor or Supabase CLI.
-- The service-role key must never be sent to the browser.
create extension if not exists pgcrypto;

create table if not exists public.profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null default '',
  phone text not null default '',
  location text not null default '',
  headline text not null default '',
  target_roles text[] not null default '{}',
  locations text[] not null default '{}',
  min_salary_aed integer not null default 5000 check (min_salary_aed >= 0),
  years_experience integer not null default 0 check (years_experience >= 0),
  skills text[] not null default '{}',
  updated_at timestamptz not null default now()
);
create table if not exists public.saved_jobs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  job_key text not null,
  source text not null,
  source_id text not null,
  company_board text not null default '',
  title text not null,
  location text not null default '',
  workplace_type text not null default '',
  description text not null default '',
  apply_url text not null,
  created_at timestamptz not null default now(),
  unique(user_id, job_key)
);
create table if not exists public.applications (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  job_key text not null,
  title text not null,
  company text not null default '',
  apply_url text not null default '',
  status text not null default 'saved' check (status in ('saved','applied','interview','offer','rejected')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(user_id, job_key)
);
grant usage on schema public to authenticated;
grant select, insert, update, delete on public.profiles, public.saved_jobs, public.applications to authenticated;

alter table public.profiles enable row level security;
alter table public.saved_jobs enable row level security;
alter table public.applications enable row level security;
drop policy if exists "profile owner access" on public.profiles;
create policy "profile owner access" on public.profiles for all to authenticated
 using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "saved jobs owner access" on public.saved_jobs;
create policy "saved jobs owner access" on public.saved_jobs for all to authenticated
 using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "applications owner access" on public.applications;
create policy "applications owner access" on public.applications for all to authenticated
 using (auth.uid() = user_id) with check (auth.uid() = user_id);
create index if not exists saved_jobs_user_created_idx on public.saved_jobs(user_id, created_at desc);
create index if not exists applications_user_updated_idx on public.applications(user_id, updated_at desc);

create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.profiles(user_id) values (new.id)
  on conflict (user_id) do nothing;
  return new;
end;
$$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
for each row execute procedure public.handle_new_user();

-- Private per-user resume storage (uploads are limited to 10 MiB).
alter table public.profiles add column if not exists resume_path text;
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('candidate-resumes', 'candidate-resumes', false, 10485760,
        array['application/pdf','application/msword','application/vnd.openxmlformats-officedocument.wordprocessingml.document'])
on conflict (id) do update set public = false, file_size_limit = 10485760,
  allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "resume owner read" on storage.objects;
create policy "resume owner read" on storage.objects for select to authenticated
  using (bucket_id = 'candidate-resumes' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "resume owner upload" on storage.objects;
create policy "resume owner upload" on storage.objects for insert to authenticated
  with check (bucket_id = 'candidate-resumes' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "resume owner update" on storage.objects;
create policy "resume owner update" on storage.objects for update to authenticated
  using (bucket_id = 'candidate-resumes' and (storage.foldername(name))[1] = auth.uid()::text)
  with check (bucket_id = 'candidate-resumes' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "resume owner delete" on storage.objects;
create policy "resume owner delete" on storage.objects for delete to authenticated
  using (bucket_id = 'candidate-resumes' and (storage.foldername(name))[1] = auth.uid()::text);
