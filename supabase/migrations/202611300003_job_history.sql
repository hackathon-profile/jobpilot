-- Preserve every discovered opportunity and every user decision in the application history.
-- Existing rows remain intact; skipped/discovered records are retained for deduplication.
alter table public.applications
  drop constraint if exists applications_status_check;

alter table public.applications
  add constraint applications_status_check
  check (status in (
    'discovered',
    'saved',
    'applied',
    'interview',
    'offer',
    'rejected',
    'skipped',
    'captcha',
    'failed'
  ));

create index if not exists applications_user_status_updated_idx
  on public.applications(user_id, status, updated_at desc);
