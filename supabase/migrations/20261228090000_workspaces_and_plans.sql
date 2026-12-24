-- One workspace per company: shared projects, a plan with monthly limits, payments and invitations.
-- An empty limit means no limit. A plan that does not renew (the trial) counts its use once, not per month.
create table public.plans (
  id text primary key check (id ~ '^[a-z][a-z0-9_]{0,30}$'), name text not null check (char_length(name) between 1 and 60),
  price_usd numeric not null default 0 check (price_usd >= 0), renews boolean not null default true,
  ai_usd numeric check (ai_usd >= 0), cad_jobs integer check (cad_jobs >= 0), projects integer check (projects >= 0),
  members integer check (members >= 1), storage_mb integer check (storage_mb >= 0),
  product_id text unique, for_sale boolean not null default false, sort integer not null default 0
);
insert into public.plans(id,name,price_usd,renews,ai_usd,cad_jobs,projects,members,storage_mb,for_sale,sort) values
  ('internal','Unlimited',0,true,null,null,null,null,null,false,0),
  ('trial','Free trial',0,false,1,100,3,1,50,false,1),
  ('maker','Maker',29,true,10,1500,50,1,1000,true,2),
  ('team','Team',99,true,40,6000,500,5,5000,true,3),
  -- After a paid plan ends, people can still open and export their work.
  ('ended','No active plan',0,true,0,100,0,1,0,false,4);
-- AI use that is bought once and stays until it is used.
create table public.ai_packs (
  id text primary key check (id ~ '^[a-z][a-z0-9_]{0,30}$'), name text not null check (char_length(name) between 1 and 60),
  price_usd numeric not null check (price_usd >= 0), ai_usd numeric not null check (ai_usd > 0),
  product_id text unique, for_sale boolean not null default false
);
insert into public.ai_packs(id,name,price_usd,ai_usd,for_sale) values ('extra','Extra AI use',15,10,true);

create table public.workspaces (
  id uuid primary key default gen_random_uuid(), name text not null check (char_length(name) between 1 and 100),
  plan text not null default 'trial' references public.plans(id), active boolean not null default true,
  -- Filled by the payment company. Without a subscription, use is counted per calendar month.
  payment text check (payment in ('active','ending','past_due')), period_start date, paid_until timestamptz,
  created_at timestamptz not null default now()
);
create index workspaces_plan on public.workspaces(plan);
create table public.workspace_members (
  user_id uuid primary key references public.profiles(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  role text not null default 'member' check (role in ('owner','member')), created_at timestamptz not null default now()
);
create index workspace_members_workspace on public.workspace_members(workspace_id);
create table public.workspace_invites (
  id uuid primary key default gen_random_uuid(), workspace_id uuid not null references public.workspaces(id) on delete cascade,
  email text not null check (email = lower(email)), token_hash text not null unique,
  expires_at timestamptz not null default now() + interval '7 days', created_at timestamptz not null default now(),
  unique(workspace_id, email)
);
create table public.workspace_periods (
  workspace_id uuid not null references public.workspaces(id) on delete cascade, period date not null,
  cad_jobs integer not null default 0, primary key(workspace_id, period)
);
-- One row per AI call. It is written before the call with the highest possible cost, and corrected after it.
create table public.ai_usage (
  -- The row stays without a name when the workspace is deleted, so that deleting trials does not empty the shared trial count.
  id bigint generated always as identity primary key, workspace_id uuid references public.workspaces(id) on delete set null,
  period date not null, plan text not null, user_id uuid references public.profiles(id) on delete set null,
  job_id uuid references public.design_jobs(id) on delete set null, model text not null, usd numeric not null check (usd >= 0),
  extra_usd numeric not null default 0 check (extra_usd >= 0),  -- the part taken from bought AI use, and not from the plan
  settled boolean not null default false, input bigint not null default 0, cached bigint not null default 0,
  output bigint not null default 0, created_at timestamptz not null default now()
);
create index ai_usage_workspace on public.ai_usage(workspace_id, period);
create index ai_usage_trial on public.ai_usage(created_at) where plan = 'trial';
create index ai_usage_user on public.ai_usage(user_id);
create index ai_usage_job on public.ai_usage(job_id);
create table public.ai_credits (
  order_id text primary key, workspace_id uuid not null references public.workspaces(id) on delete cascade,
  usd numeric not null check (usd >= 0), refunded numeric not null default 0 check (refunded between 0 and 1),
  created_at timestamptz not null default now()
);
create index ai_credits_workspace on public.ai_credits(workspace_id);

-- Everyone who already has an account keeps working without limits, in a workspace of their own.
do $$ declare p record; w uuid; begin
  for p in select id, display_name from public.profiles loop
    insert into public.workspaces(name,plan) values(left(p.display_name,80),'internal') returning id into w;
    insert into public.workspace_members(user_id,workspace_id,role) values(p.id,w,'owner');
  end loop;
end $$;
alter table public.projects add column workspace_id uuid references public.workspaces(id);
update public.projects p set workspace_id=m.workspace_id from public.workspace_members m where m.user_id=p.owner_id;
alter table public.projects alter column workspace_id set not null;
create index projects_workspace_updated on public.projects(workspace_id, updated_at desc);

create function public.workspace_of(p_user uuid) returns uuid language plpgsql security invoker set search_path='' as $$
declare w uuid; p public.profiles;
begin
  select workspace_id into w from public.workspace_members where user_id=p_user;
  if w is not null then return w; end if;
  perform pg_advisory_xact_lock(hashtext('workspace:'||p_user));
  select workspace_id into w from public.workspace_members where user_id=p_user;
  if w is not null then return w; end if;
  select * into p from public.profiles where id=p_user;
  if p.id is null then raise exception 'NOT_FOUND'; end if;
  insert into public.workspaces(name,plan) values(left(p.display_name,80), case when p.role='admin' then 'internal' else 'trial' end) returning id into w;
  insert into public.workspace_members(user_id,workspace_id,role) values(p_user,w,'owner');
  return w;
end $$;

create function public.set_project_workspace() returns trigger language plpgsql security invoker set search_path='' as $$
begin
  if new.workspace_id is null then new.workspace_id := public.workspace_of(new.owner_id); end if;
  return new;
end $$;
create trigger projects_workspace before insert on public.projects for each row execute function public.set_project_workspace();

-- The month that use is counted for: from the day of payment, or the calendar month. A trial has one period for ever.
create function public.plan_period(p_workspace uuid) returns date language sql stable security invoker set search_path='' as $$
  select case when p.renews then coalesce(w.period_start, date_trunc('month', now() at time zone 'utc')::date) else date '2000-01-01' end
  from public.workspaces w join public.plans p on p.id=w.plan where w.id=p_workspace $$;
-- AI money that is left: from the plan (empty means no limit) and from bought AI use, which works with any plan except the trial.
create function public.ai_left(p_workspace uuid, out plan_usd numeric, out extra_usd numeric) language sql stable security invoker set search_path='' as $$
  -- greatest() skips an empty value, so "no limit" must be kept apart.
  select case when p.ai_usd is not null then greatest(0, p.ai_usd - coalesce((select sum(u.usd - u.extra_usd) from public.ai_usage u
      where u.workspace_id=w.id and u.period=public.plan_period(w.id)),0)) end,
    case when p.renews then greatest(0, coalesce((select sum(c.usd*(1-c.refunded)) from public.ai_credits c where c.workspace_id=w.id),0)
      - coalesce((select sum(u.extra_usd) from public.ai_usage u where u.workspace_id=w.id),0)) else 0 end
  from public.workspaces w join public.plans p on p.id=w.plan where w.id=p_workspace $$;

create function public.can_use_project(p_project uuid, p_user uuid) returns boolean language sql stable security invoker set search_path='' as $$
  select exists(select 1 from public.projects p join public.workspace_members m on m.workspace_id=p.workspace_id
    where p.id=p_project and m.user_id=p_user) $$;
create function public.project_for(p_project uuid, p_user uuid) returns setof public.projects language sql stable security invoker set search_path='' as $$
  select p.* from public.projects p join public.workspace_members m on m.workspace_id=p.workspace_id where p.id=p_project and m.user_id=p_user $$;
create function public.projects_for(p_user uuid) returns setof public.projects language sql stable security invoker set search_path='' as $$
  select p.* from public.projects p join public.workspace_members m on m.workspace_id=p.workspace_id where m.user_id=p_user order by p.updated_at desc $$;

create function public.create_project(p_user uuid, p_name text) returns setof public.projects
language plpgsql security invoker set search_path='' as $$
declare mine uuid := public.workspace_of(p_user); w public.workspaces; most integer;
begin
  select * into w from public.workspaces where id=mine for update;
  if not w.active then raise exception 'WORKSPACE_PAUSED'; end if;
  select projects into most from public.plans where id=w.plan;
  if (select count(*) from public.projects where workspace_id=w.id) >= most then raise exception 'PROJECT_LIMIT'; end if;
  return query insert into public.projects(name,owner_id,workspace_id) values(p_name,p_user,w.id) returning *;
end $$;

-- New accounts. The API calls these only after the sign-in service has confirmed the email address.
create function public.create_workspace(p_user uuid, p_email text, p_name text, p_company text, p_plan text) returns uuid
language plpgsql security invoker set search_path='' as $$
declare w uuid;
begin
  if exists(select 1 from public.profiles where id=p_user) then raise exception 'ACCOUNT_EXISTS'; end if;
  insert into public.profiles(id,email,display_name,must_change_password) values(p_user,p_email,p_name,false);
  insert into public.workspaces(name,plan) values(p_company,p_plan) returning id into w;
  insert into public.workspace_members(user_id,workspace_id,role) values(p_user,w,'owner');
  return w;
end $$;

create function public.join_workspace(p_user uuid, p_email text, p_name text, p_token_hash text) returns uuid
language plpgsql security invoker set search_path='' as $$
declare i public.workspace_invites; w public.workspaces; old uuid; most integer;
begin
  select * into i from public.workspace_invites where token_hash=p_token_hash for update;
  if i.id is null or i.expires_at<now() or i.email<>lower(p_email) then raise exception 'INVITE_INVALID'; end if;
  select * into w from public.workspaces where id=i.workspace_id for update;
  select members into most from public.plans where id=w.plan;
  if (select count(*) from public.workspace_members where workspace_id=w.id) >= most then raise exception 'MEMBER_LIMIT'; end if;
  insert into public.profiles(id,email,display_name,must_change_password) values(p_user,p_email,p_name,false) on conflict(id) do nothing;
  select workspace_id into old from public.workspace_members where user_id=p_user;
  if old is not null then
    -- A person can move only out of an empty workspace of their own, so no project is ever left without people.
    if old=w.id or exists(select 1 from public.projects where workspace_id=old)
      or (select count(*) from public.workspace_members where workspace_id=old)>1 then raise exception 'ALREADY_IN_WORKSPACE'; end if;
    delete from public.workspace_members where user_id=p_user;
  end if;
  insert into public.workspace_members(user_id,workspace_id) values(p_user,w.id);
  delete from public.workspace_invites where id=i.id;
  return w.id;
end $$;

create function public.invite_member(p_user uuid, p_email text, p_token_hash text) returns void
language plpgsql security invoker set search_path='' as $$
declare w public.workspaces; most integer;
begin
  select x.* into w from public.workspaces x join public.workspace_members m on m.workspace_id=x.id
    where m.user_id=p_user and m.role='owner' for update of x;
  if w.id is null then raise exception 'OWNER_ONLY'; end if;
  delete from public.workspace_invites where workspace_id=w.id and (expires_at<now() or email=lower(p_email));
  select members into most from public.plans where id=w.plan;
  if (select count(*) from public.workspace_members where workspace_id=w.id)
     + (select count(*) from public.workspace_invites where workspace_id=w.id) >= most then raise exception 'MEMBER_LIMIT'; end if;
  insert into public.workspace_invites(workspace_id,email,token_hash) values(w.id,lower(p_email),p_token_hash);
end $$;

create function public.remove_member(p_user uuid, p_member uuid) returns void
language plpgsql security invoker set search_path='' as $$
begin
  delete from public.workspace_members t using public.workspace_members me
    where me.user_id=p_user and me.role='owner' and t.workspace_id=me.workspace_id and t.user_id=p_member and t.role<>'owner';
  if not found then raise exception 'NOT_FOUND'; end if;
end $$;

create function public.workspace_use(p_workspace uuid) returns jsonb language sql stable security invoker set search_path='' as $$
  select jsonb_build_object(
    'aiUsd', coalesce((select sum(usd-extra_usd) from public.ai_usage where workspace_id=w.id and period=public.plan_period(w.id)),0),
    'extraAiUsd', (select extra_usd from public.ai_left(w.id)),
    'cadJobs', coalesce((select cad_jobs from public.workspace_periods where workspace_id=w.id and period=public.plan_period(w.id)),0),
    'projects', (select count(*) from public.projects where workspace_id=w.id),
    'members', (select count(*) from public.workspace_members where workspace_id=w.id),
    'storageMb', round(coalesce((select sum(f.bytes) from public.design_files f join public.projects j on j.id=f.project_id where j.workspace_id=w.id),0)/1048576.0,1))
  from public.workspaces w where w.id=p_workspace $$;

create function public.workspace_state(p_user uuid) returns jsonb language plpgsql security invoker set search_path='' as $$
declare here uuid := public.workspace_of(p_user); w public.workspaces; mine text;
begin
  select * into w from public.workspaces where id=here;
  select role into mine from public.workspace_members where user_id=p_user;
  return jsonb_build_object('id',w.id,'name',w.name,'active',w.active,'role',mine,'payment',w.payment,'paidUntil',w.paid_until,
    'plan',(select to_jsonb(p) from public.plans p where p.id=w.plan),'used',public.workspace_use(w.id),
    'members',(select jsonb_agg(jsonb_build_object('id',f.id,'name',f.display_name,'email',f.email,'role',m.role) order by m.created_at)
      from public.workspace_members m join public.profiles f on f.id=m.user_id where m.workspace_id=w.id),
    'invites',case when mine='owner' then coalesce((select jsonb_agg(jsonb_build_object('id',i.id,'email',i.email,'expiresAt',i.expires_at) order by i.created_at)
      from public.workspace_invites i where i.workspace_id=w.id and i.expires_at>now()),'[]') else '[]' end,
    'offers',coalesce((select jsonb_agg(to_jsonb(p) order by p.sort) from public.plans p where p.for_sale),'[]'),
    'packs',coalesce((select jsonb_agg(to_jsonb(k) order by k.price_usd) from public.ai_packs k where k.for_sale),'[]'));
end $$;

create function public.workspace_list() returns jsonb language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(jsonb_build_object('id',w.id,'name',w.name,'plan',w.plan,'active',w.active,'payment',w.payment,'createdAt',w.created_at,
    'owner',(select f.email from public.workspace_members m join public.profiles f on f.id=m.user_id where m.workspace_id=w.id and m.role='owner' limit 1),
    'used',public.workspace_use(w.id)) order by w.created_at desc),'[]') from public.workspaces w $$;

-- Reserves the highest cost of one AI call, so that several chats at once cannot pass a limit together.
-- Returns how many tokens the answer may have; a small rest gives a shorter answer.
create function public.reserve_ai(p_job uuid, p_model text, p_input_usd numeric, p_token_usd numeric, p_tokens integer) returns jsonb
language plpgsql security invoker set search_path='' as $$
declare j public.design_jobs; w public.workspaces; own numeric; extra numeric; room numeric; rest numeric; give integer; cost numeric; made bigint;
begin
  select * into j from public.design_jobs where id=p_job;
  select x.* into w from public.workspaces x join public.projects t on t.workspace_id=x.id where t.id=j.project_id for update of x;
  if w.id is null then raise exception 'NOT_FOUND'; end if;
  if not w.active then raise exception 'WORKSPACE_PAUSED'; end if;
  if w.payment='past_due' then raise exception 'PAYMENT_DUE'; end if;
  select plan_usd,extra_usd into own,extra from public.ai_left(w.id);
  room := own + extra;
  if w.plan='trial' then
    -- All free trials together share one monthly amount, so many new accounts cannot become a large bill.
    perform pg_advisory_xact_lock(hashtext('trial-ai'));
    rest := coalesce((select (settings->>'trialMonthlyUsd')::numeric from public.app_settings where id),5)
      - coalesce((select sum(usd) from public.ai_usage where plan='trial' and created_at>=date_trunc('month',now())),0);
    if rest - p_input_usd < 1500*p_token_usd and coalesce(room,rest) > rest then raise exception 'TRIAL_POOL_EMPTY'; end if;
    room := least(room,rest);
  end if;
  give := p_tokens;
  if room is not null and p_input_usd + p_tokens*p_token_usd > room then
    if p_token_usd=0 or room - p_input_usd < 1500*p_token_usd then raise exception 'AI_LIMIT'; end if;
    give := floor((room-p_input_usd)/p_token_usd);
  end if;
  cost := p_input_usd+give*p_token_usd;
  insert into public.ai_usage(workspace_id,period,plan,user_id,job_id,model,usd,extra_usd)
    values(w.id,public.plan_period(w.id),w.plan,j.owner_id,p_job,p_model,cost,greatest(0,cost-coalesce(own,cost))) returning id into made;
  return jsonb_build_object('id',made,'tokens',give,'own',w.plan='internal');
end $$;
create function public.settle_ai(p_id bigint, p_usd numeric, p_input bigint, p_cached bigint, p_output bigint) returns void
language sql security invoker set search_path='' as $$
  -- The plan pays first, so what was reserved too much goes back to the bought AI use first.
  update public.ai_usage set usd=p_usd,extra_usd=greatest(0,p_usd-(usd-extra_usd)),input=p_input,cached=p_cached,output=p_output,settled=true
    where id=p_id and not settled $$;

-- What the payment company says about a workspace. It can be repeated safely, in any order.
-- Without a running subscription, a plan that was paid ends; a plan chosen by the administrator stays.
create function public.set_subscription(p_workspace uuid, p_product text, p_payment text, p_start date, p_until timestamptz) returns void
language plpgsql security invoker set search_path='' as $$
declare bought text;
begin
  if p_product is null then
    update public.workspaces set plan='ended',payment=null,period_start=null,paid_until=null where id=p_workspace and payment is not null;
    return;
  end if;
  select id into bought from public.plans where product_id=p_product;
  if bought is null then raise exception 'PRODUCT_UNKNOWN'; end if;
  update public.workspaces set plan=bought,payment=p_payment,period_start=p_start,paid_until=p_until where id=p_workspace;
end $$;
create function public.add_ai_credit(p_workspace uuid, p_order text, p_usd numeric, p_refunded numeric) returns void
language sql security invoker set search_path='' as $$
  insert into public.ai_credits(order_id,workspace_id,usd,refunded) values(p_order,p_workspace,p_usd,p_refunded)
    on conflict(order_id) do update set refunded=excluded.refunded $$;

-- The Studio functions now ask for membership in the workspace, and count the work.
create or replace function public.start_design_job(p_project uuid, p_owner uuid, p_kind text, p_request jsonb, p_environment text)
returns uuid language plpgsql security invoker set search_path='' as $$
declare base integer; job uuid; w public.workspaces; p public.plans; done integer;
begin
  if not public.can_use_project(p_project,p_owner) then raise exception 'NOT_FOUND'; end if;
  if exists(select 1 from public.app_settings where (settings->>'emergencyStop')::boolean) then raise exception 'EMERGENCY_STOP'; end if;
  select x.* into w from public.workspaces x join public.projects t on t.workspace_id=x.id where t.id=p_project;
  if not w.active then raise exception 'WORKSPACE_PAUSED'; end if;
  select * into p from public.plans where id=w.plan;
  insert into public.designs(project_id) values(p_project) on conflict do nothing;
  select current_number into base from public.designs where project_id=p_project for update;
  if exists(select 1 from public.design_jobs where project_id=p_project and status in ('queued','running')) then
    raise exception 'STUDIO_BUSY'; end if;
  if (p_request->>'base')::integer is distinct from base and p_kind <> 'inspect' then raise exception 'STALE_REVISION'; end if;
  if p_kind='chat' and w.payment='past_due' then raise exception 'PAYMENT_DUE'; end if;
  if p_kind='chat' and (select plan_usd+extra_usd <= 0 from public.ai_left(w.id)) then raise exception 'AI_LIMIT'; end if;
  insert into public.workspace_periods as t(workspace_id,period,cad_jobs) values(w.id,public.plan_period(w.id),1)
    on conflict(workspace_id,period) do update set cad_jobs=t.cad_jobs+1 returning cad_jobs into done;
  if done > p.cad_jobs then raise exception 'CAD_LIMIT'; end if;
  insert into public.design_jobs(project_id,owner_id,kind,request,base_number,environment)
    values(p_project,p_owner,p_kind,p_request,base,p_environment) returning id into job;
  if p_kind='chat' then
    insert into public.design_messages(project_id,job_id,role,content) values(p_project,job,'user',p_request->>'message');
  end if;
  return job;
end $$;

create or replace function public.open_design_revision(p_project uuid, p_owner uuid, p_base integer, p_number integer)
returns void language plpgsql security invoker set search_path='' as $$
declare now_at integer;
begin
  if not public.can_use_project(p_project,p_owner) then raise exception 'NOT_FOUND'; end if;
  select current_number into now_at from public.designs where project_id=p_project for update;
  if exists(select 1 from public.design_jobs where project_id=p_project and status in ('queued','running')) then
    raise exception 'STUDIO_BUSY'; end if;
  if now_at is distinct from p_base then raise exception 'STALE_REVISION'; end if;
  if p_number<>0 and not exists(select 1 from public.design_revisions where project_id=p_project and number=p_number) then
    raise exception 'NOT_FOUND'; end if;
  update public.designs set current_number=p_number, updated_at=now() where project_id=p_project;
end $$;

-- The person who made a project, or the owner of the workspace, may delete it.
create or replace function public.delete_project(p_project uuid, p_owner uuid)
returns text language plpgsql security definer set search_path='' as $$
declare work uuid[]; box text;
begin
  perform 1 from public.projects p join public.workspace_members m on m.workspace_id=p.workspace_id and m.user_id=p_owner
    where p.id=p_project and (p.owner_id=p_owner or m.role='owner') for update of p;
  if not found then raise exception 'NOT_FOUND'; end if;
  if exists(select 1 from public.runs where project_id=p_project and status in ('queued','running'))
    or exists(select 1 from public.design_jobs where project_id=p_project and status in ('queued','running')) then
    raise exception 'PROJECT_BUSY'; end if;
  select coalesce(array_agg(id),'{}') into work from public.runs where project_id=p_project;
  select sandbox into box from public.designs where project_id=p_project;

  update public.projects set current_revision_id=null where id=p_project;
  update public.runs set base_revision_id=null, predecessor_run_id=null where project_id=p_project;
  delete from public.feedback where project_id=p_project;
  delete from public.calculations where project_id=p_project;
  delete from public.project_acceptance_plans where project_id=p_project;
  delete from public.project_records where project_id=p_project;
  delete from public.messages where project_id=p_project;
  delete from public.revisions where project_id=p_project;
  delete from public.candidate_versions where run_id=any(work);
  delete from public.execution_outbox where run_id=any(work);
  delete from public.generations where run_id=any(work);
  delete from public.research_jobs where run_id=any(work);
  delete from public.resource_usage where run_id=any(work);
  -- The saved steps of the design agent exist only where it has run.
  if to_regclass('public.checkpoints') is not null then
    execute 'delete from public.checkpoint_writes where thread_id=any($1)' using work::text[];
    execute 'delete from public.checkpoint_blobs where thread_id=any($1)' using work::text[];
    execute 'delete from public.checkpoints where thread_id=any($1)' using work::text[];
  end if;
  delete from public.runs where project_id=p_project;
  delete from public.projects where id=p_project;
  return box;
end $$;

-- Closes an account. The API first asks what stands in the way (p_check), then deletes the projects of an owner, then calls it again.
-- Projects that a member made stay in the workspace, and belong to its owner from then on.
create function public.close_account(p_user uuid, p_check boolean) returns text language plpgsql security invoker set search_path='' as $$
declare m public.workspace_members; w public.workspaces; boss uuid; t text;
begin
  if exists(select 1 from public.profiles where id=p_user and (role='admin' or is_public_demo)) then raise exception 'ACCOUNT_PROTECTED'; end if;
  select * into w from public.workspaces where id=public.workspace_of(p_user) for update;
  select * into m from public.workspace_members where user_id=p_user;
  if m.role='owner' then
    if exists(select 1 from public.workspace_members where workspace_id=w.id and user_id<>p_user) then raise exception 'WORKSPACE_HAS_PEOPLE'; end if;
    if w.payment in ('active','past_due') then raise exception 'PLAN_ACTIVE'; end if;
    if exists(select 1 from public.projects p left join public.design_jobs j on j.project_id=p.id and j.status in ('queued','running')
      left join public.runs r on r.project_id=p.id and r.status in ('queued','running')
      where p.workspace_id=w.id and (j.id is not null or r.id is not null or not p_check)) then raise exception 'PROJECT_BUSY'; end if;
    if not p_check then delete from public.workspaces where id=w.id; end if;
  elsif not p_check then
    select user_id into boss from public.workspace_members where workspace_id=w.id and role='owner';
    foreach t in array array['projects','runs','feedback','design_jobs'] loop
      execute format('update public.%I set owner_id=$1 where owner_id=$2', t) using boss, p_user;
    end loop;
  end if;
  if not p_check then delete from public.profiles where id=p_user; end if;
  return m.role;
end $$;

do $$ declare t text; f text; begin
  foreach t in array array['plans','ai_packs','workspaces','workspace_members','workspace_invites','workspace_periods','ai_usage','ai_credits'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from public, anon, authenticated', t);
    execute format('grant select, insert, update, delete on public.%I to service_role', t);
  end loop;
  foreach f in array array['workspace_of(uuid)','set_project_workspace()','plan_period(uuid)','ai_left(uuid)','can_use_project(uuid,uuid)','project_for(uuid,uuid)',
    'projects_for(uuid)','create_project(uuid,text)','create_workspace(uuid,text,text,text,text)','join_workspace(uuid,text,text,text)',
    'invite_member(uuid,text,text)','remove_member(uuid,uuid)','workspace_use(uuid)','workspace_state(uuid)','workspace_list()',
    'reserve_ai(uuid,text,numeric,numeric,integer)','settle_ai(bigint,numeric,bigint,bigint,bigint)',
    'set_subscription(uuid,text,text,date,timestamptz)','add_ai_credit(uuid,text,numeric,numeric)','close_account(uuid,boolean)'] loop
    execute 'revoke all on function public.'||f||' from public,anon,authenticated';
    execute 'grant execute on function public.'||f||' to service_role';
  end loop;
end $$;
