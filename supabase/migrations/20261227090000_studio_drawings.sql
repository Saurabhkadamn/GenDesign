-- The Design Studio can make drawing sheets.
alter table public.design_jobs drop constraint design_jobs_kind_check;
alter table public.design_jobs add constraint design_jobs_kind_check
  check (kind in ('evaluate','preview','simulate','export','inspect','chat','draw'));
