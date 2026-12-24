-- Errors that the administrator should know about. Only the place and the type of an error, never private content.
create table public.app_errors (
  id bigint generated always as identity primary key, place text not null check (char_length(place) between 1 and 80),
  kind text not null check (char_length(kind) between 1 and 120), created_at timestamptz not null default now()
);
create index app_errors_place on public.app_errors(place, kind, created_at desc);

-- Saves an error. Returns true when the same error was not seen in the last hour, so that one email is enough.
create function public.note_error(p_place text, p_kind text) returns boolean language plpgsql security invoker set search_path='' as $$
declare first boolean;
begin
  perform pg_advisory_xact_lock(hashtext('error:'||p_place||p_kind));
  first := not exists(select 1 from public.app_errors where place=left(p_place,80) and kind=left(p_kind,120) and created_at>now()-interval '1 hour');
  delete from public.app_errors where created_at<now()-interval '30 days';
  insert into public.app_errors(place,kind) values(left(p_place,80),left(p_kind,120));
  return first;
end $$;

-- A daily copy of every table. Saved steps of the chat engine are left out: they are large and only matter while a chat runs.
create function public.backup_tables() returns setof text language sql stable security invoker set search_path='' as $$
  select c.relname::text from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid=c.relnamespace
  where n.nspname='public' and c.relkind='r' and c.relname not like 'checkpoint%' and c.relname<>'app_errors' order by 1 $$;
create function public.backup_rows(p_table text, p_from integer, p_most integer) returns jsonb
language plpgsql stable security invoker set search_path='' as $$
declare keys text; found jsonb;
begin
  if p_table not in (select public.backup_tables()) then raise exception 'NOT_FOUND'; end if;
  select string_agg(quote_ident(a.attname), ',' order by a.attnum) into keys from pg_catalog.pg_index i
    join pg_catalog.pg_attribute a on a.attrelid=i.indrelid and a.attnum=any(i.indkey)
    where i.indrelid=format('public.%I',p_table)::regclass and i.indisprimary;
  execute format('select coalesce(jsonb_agg(to_jsonb(t)),''[]'') from (select * from public.%I order by %s offset $1 limit $2) t', p_table, coalesce(keys,'1'))
    into found using p_from, p_most;
  return found;
end $$;

do $$ declare f text; begin
  alter table public.app_errors enable row level security;
  revoke all on public.app_errors from public, anon, authenticated;
  grant select, insert, delete on public.app_errors to service_role;
  foreach f in array array['note_error(text,text)','backup_tables()','backup_rows(text,integer,integer)'] loop
    execute 'revoke all on function public.'||f||' from public,anon,authenticated';
    execute 'grant execute on function public.'||f||' to service_role';
  end loop;
end $$;
