-- Gmail OAuth refresh tokens are encrypted by the application before storage.
create table if not exists public.gmail_connections (
  user_id uuid primary key references auth.users(id) on delete cascade,
  gmail_address text not null,
  encrypted_refresh_token text not null,
  scopes text not null,
  connected_at timestamptz not null default now()
);
alter table public.gmail_connections enable row level security;
revoke all on public.gmail_connections from anon, authenticated;
-- Only the backend service role may read or write encrypted OAuth credentials.
