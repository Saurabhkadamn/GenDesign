-- Direct Claude and OpenAI connections, a prompt-cache switch, and token use of the Studio.
do $$ declare t text; begin
  foreach t in array array['model_configs','model_config_candidates'] loop
    execute format('alter table public.%I drop constraint if exists model_configs_provider_check', t);
    execute format('alter table public.%I add constraint model_configs_provider_check
      check (provider in (''openrouter'',''openai_compatible'',''anthropic'',''openai''))', t);
    execute format('alter table public.%I add column prompt_cache text not null default ''auto''
      check (prompt_cache in (''auto'',''off''))', t);
  end loop;
end $$;

create or replace function public.stage_model_candidate(p_role text,p_expected_version integer,p_config jsonb)
returns integer language plpgsql security invoker set search_path='' as $$
declare current_version integer; next_version integer;
begin
  perform pg_advisory_xact_lock(hashtext('forma-model:'||p_role));
  select greatest(coalesce((select version from public.model_configs where role=p_role),0),
                  coalesce((select version from public.model_config_candidates where role=p_role),0)) into current_version;
  if current_version<>p_expected_version then raise exception 'STALE_MODEL_CONFIGURATION'; end if;
  next_version:=current_version+1;
  delete from public.model_config_candidates where role=p_role;
  insert into public.model_config_candidates(role,provider,base_url,model_id,max_output_tokens,
    encrypted_key,key_hint,active,tested_at,version,context_length,reasoning_token_reserve,data_collection,qualification,prompt_cache)
  values(p_role,p_config->>'provider',p_config->>'base_url',p_config->>'model_id',
    (p_config->>'max_output_tokens')::integer,p_config->>'encrypted_key',p_config->>'key_hint',false,null,next_version,
    (p_config->>'context_length')::integer,coalesce((p_config->>'reasoning_token_reserve')::integer,0),
    coalesce(p_config->>'data_collection','deny'),'{}',coalesce(p_config->>'prompt_cache','auto'));
  return next_version;
end $$;

-- The resolved name may differ from the requested one (a release date, or a name chosen on a
-- company gateway). The API decides that during the test and records the rule it used. Any other
-- difference is a substituted model and is refused here as well.
create or replace function public.activate_model_candidate(p_role text,p_version integer) returns boolean
language plpgsql security invoker set search_path='' as $$
declare c public.model_config_candidates;
begin
  perform pg_advisory_xact_lock(hashtext('forma-model:'||p_role));
  select * into c from public.model_config_candidates where role=p_role for update;
  if c.role is null or c.version<>p_version or c.tested_at is null
    or c.qualification->>'protocol' is distinct from 'multi_turn_tools_v1'
    or c.qualification->>'identityStable' is distinct from 'true'
    or c.qualification->>'requestedModel' is distinct from c.model_id
    or coalesce(c.qualification->>'resolvedModel','')=''
    or (c.qualification->>'resolvedModel'<>c.model_id and coalesce(c.qualification->>'nameRule','') not in ('release','chosen'))
    then return false; end if;
  insert into public.model_configs(role,provider,base_url,model_id,max_output_tokens,
    encrypted_key,key_hint,active,tested_at,version,context_length,reasoning_token_reserve,data_collection,qualification,prompt_cache)
  values(c.role,c.provider,c.base_url,c.model_id,c.max_output_tokens,c.encrypted_key,c.key_hint,true,c.tested_at,c.version,
    c.context_length,c.reasoning_token_reserve,c.data_collection,c.qualification,c.prompt_cache)
  on conflict(role) do update set provider=excluded.provider,base_url=excluded.base_url,
    model_id=excluded.model_id,max_output_tokens=excluded.max_output_tokens,
    encrypted_key=excluded.encrypted_key,key_hint=excluded.key_hint,active=true,
    tested_at=excluded.tested_at,version=excluded.version,context_length=excluded.context_length,
    reasoning_token_reserve=excluded.reasoning_token_reserve,data_collection=excluded.data_collection,
    qualification=excluded.qualification,prompt_cache=excluded.prompt_cache,updated_at=now();
  delete from public.model_config_candidates where role=p_role and version=p_version;
  return true;
end $$;

-- Tokens used by Studio chats, for the administrator.
create function public.studio_usage(p_days integer) returns jsonb
language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(to_jsonb(u) order by u.input desc),'[]') from (
    select result->'usage'->>'model' as model, count(*) as chats,
      sum(coalesce((result->'usage'->>'input')::bigint,0)) as input,
      sum(coalesce((result->'usage'->>'cached')::bigint,0)) as cached,
      sum(coalesce((result->'usage'->>'written')::bigint,0)) as written,
      sum(coalesce((result->'usage'->>'output')::bigint,0)) as output,
      sum((result->'usage'->>'cost')::numeric) as cost
    from public.design_jobs
    where kind='chat' and created_at>now()-make_interval(days=>p_days) and result ? 'usage' group by 1) u;
$$;
revoke all on function public.studio_usage(integer) from public,anon,authenticated;
grant execute on function public.studio_usage(integer) to service_role;
