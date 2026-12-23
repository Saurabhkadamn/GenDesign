-- Design Studio: editable feature models, their history, files and background jobs.
create table public.designs (
  project_id uuid primary key references public.projects(id) on delete cascade,
  current_number integer not null default 0 check (current_number >= 0),
  sandbox text, updated_at timestamptz not null default now()
);
create table public.design_revisions (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.designs(project_id) on delete cascade,
  number integer not null check (number > 0), parent_number integer not null check (parent_number >= 0),
  author text not null check (author in ('user','assistant')), message text not null check (char_length(message) between 1 and 2000),
  model jsonb not null, report jsonb not null, changes jsonb, files jsonb not null default '{}',
  created_at timestamptz not null default now(), unique(project_id, number)
);
create table public.design_files (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  name text not null check (char_length(name) between 1 and 200), stored_name text not null unique,
  bytes bigint not null check (bytes > 0 and bytes <= 41943040),
  summary jsonb, created_at timestamptz not null default now()
);
create index design_files_project on public.design_files(project_id, created_at);
create table public.design_jobs (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  owner_id uuid not null references public.profiles(id),
  kind text not null check (kind in ('evaluate','preview','simulate','export','inspect','chat')),
  status text not null default 'queued' check (status in ('queued','running','done','failed','cancelled')),
  environment text not null, request jsonb not null, state jsonb not null default '{}', result jsonb, progress text,
  base_number integer not null, worker text, lease_until timestamptz,
  created_at timestamptz not null default now(), updated_at timestamptz not null default now()
);
create index design_jobs_project on public.design_jobs(project_id, created_at desc);
create index design_jobs_owner on public.design_jobs(owner_id);
-- Only one piece of work changes or reads a design at a time.
create unique index design_jobs_one_active on public.design_jobs(project_id) where status in ('queued','running');
create table public.design_messages (
  id bigint generated always as identity primary key,
  project_id uuid not null references public.projects(id) on delete cascade,
  job_id uuid references public.design_jobs(id) on delete set null,
  role text not null check (role in ('user','assistant')), content text not null check (char_length(content) between 1 and 20000),
  created_at timestamptz not null default now()
);
create index design_messages_project on public.design_messages(project_id, id);
create index design_messages_job on public.design_messages(job_id);

do $$ declare t text; begin
  foreach t in array array['designs','design_revisions','design_files','design_jobs','design_messages'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from public, anon, authenticated', t);
    execute format('grant select, insert, update, delete on public.%I to service_role', t);
  end loop;
end $$;

create function public.start_design_job(p_project uuid, p_owner uuid, p_kind text, p_request jsonb, p_environment text)
returns uuid language plpgsql security invoker set search_path='' as $$
declare base integer; job uuid;
begin
  if not exists(select 1 from public.projects where id=p_project and owner_id=p_owner) then raise exception 'NOT_FOUND'; end if;
  if exists(select 1 from public.app_settings where (settings->>'emergencyStop')::boolean) then raise exception 'EMERGENCY_STOP'; end if;
  insert into public.designs(project_id) values(p_project) on conflict do nothing;
  select current_number into base from public.designs where project_id=p_project for update;
  if exists(select 1 from public.design_jobs where project_id=p_project and status in ('queued','running')) then
    raise exception 'STUDIO_BUSY'; end if;
  if (p_request->>'base')::integer is distinct from base and p_kind <> 'inspect' then raise exception 'STALE_REVISION'; end if;
  insert into public.design_jobs(project_id,owner_id,kind,request,base_number,environment)
    values(p_project,p_owner,p_kind,p_request,base,p_environment) returning id into job;
  if p_kind='chat' then
    insert into public.design_messages(project_id,job_id,role,content) values(p_project,job,'user',p_request->>'message');
  end if;
  return job;
end $$;

create function public.claim_design_job(p_job uuid, p_worker text, p_environment text)
returns boolean language plpgsql security invoker set search_path='' as $$
begin
  update public.design_jobs set status='running', worker=p_worker, lease_until=now()+interval '6 minutes', updated_at=now()
    where id=p_job and environment=p_environment
      and (status='queued' or (status='running' and (worker=p_worker or lease_until<now())));
  return found;
end $$;

create function public.save_design_job(p_job uuid, p_worker text, p_state jsonb, p_progress text)
returns boolean language plpgsql security invoker set search_path='' as $$
begin
  update public.design_jobs set state=coalesce(p_state,state), progress=coalesce(p_progress,progress),
      lease_until=now()+interval '6 minutes', updated_at=now()
    where id=p_job and worker=p_worker and status='running';
  return found;
end $$;

-- Saves the outcome, an optional new revision and the reply in one step.
create function public.finish_design_job(p_job uuid, p_worker text, p_status text, p_result jsonb, p_revision jsonb, p_reply text)
returns integer language plpgsql security invoker set search_path='' as $$
declare j public.design_jobs; now_at integer; next_number integer;
begin
  select * into j from public.design_jobs where id=p_job for update;
  if j.id is null or j.worker is distinct from p_worker or j.status<>'running' then return null; end if;
  if p_status not in ('done','failed') then raise exception 'INVALID_STATUS'; end if;
  if p_revision is not null then
    select current_number into now_at from public.designs where project_id=j.project_id for update;
    if now_at<>j.base_number then raise exception 'STALE_REVISION'; end if;
    select coalesce(max(number),0)+1 into next_number from public.design_revisions where project_id=j.project_id;
    insert into public.design_revisions(project_id,number,parent_number,author,message,model,report,changes,files)
      values(j.project_id,next_number,now_at,p_revision->>'author',left(p_revision->>'message',2000),
        p_revision->'model',p_revision->'report',p_revision->'changes',coalesce(p_revision->'files','{}'));
    update public.designs set current_number=next_number, updated_at=now() where project_id=j.project_id;
    update public.projects set updated_at=now() where id=j.project_id;
  end if;
  update public.design_jobs set status=p_status, result=p_result, state='{}', updated_at=now(), lease_until=null where id=p_job;
  if p_reply is not null then
    insert into public.design_messages(project_id,job_id,role,content) values(j.project_id,p_job,'assistant',left(p_reply,20000));
  end if;
  return coalesce(next_number,0);
end $$;

-- Undo and redo only move the pointer; no revision is ever lost.
create function public.open_design_revision(p_project uuid, p_owner uuid, p_base integer, p_number integer)
returns void language plpgsql security invoker set search_path='' as $$
declare now_at integer;
begin
  if not exists(select 1 from public.projects where id=p_project and owner_id=p_owner) then raise exception 'NOT_FOUND'; end if;
  select current_number into now_at from public.designs where project_id=p_project for update;
  if exists(select 1 from public.design_jobs where project_id=p_project and status in ('queued','running')) then
    raise exception 'STUDIO_BUSY'; end if;
  if now_at is distinct from p_base then raise exception 'STALE_REVISION'; end if;
  if p_number<>0 and not exists(select 1 from public.design_revisions where project_id=p_project and number=p_number) then
    raise exception 'NOT_FOUND'; end if;
  update public.designs set current_number=p_number, updated_at=now() where project_id=p_project;
end $$;

do $$ declare f text; begin
  foreach f in array array['start_design_job(uuid,uuid,text,jsonb,text)','claim_design_job(uuid,text,text)',
    'save_design_job(uuid,text,jsonb,text)','finish_design_job(uuid,text,text,jsonb,jsonb,text)',
    'open_design_revision(uuid,uuid,integer,integer)'] loop
    execute 'revoke all on function public.'||f||' from public,anon,authenticated';
    execute 'grant execute on function public.'||f||' to service_role';
  end loop;
end $$;
