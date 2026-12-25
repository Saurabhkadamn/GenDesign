-- Every version says what is still open, and a version that is worse than the open one is saved without being opened.
alter table public.design_revisions add column if not exists verdict jsonb;

-- p_revision: the version to save, as before. New and optional in it: "verdict"; "open": false keeps the present version open;
-- "drafts": more versions to keep, saved before it and never opened. Without a "model" only the drafts are saved.
create or replace function public.finish_design_job(p_job uuid, p_worker text, p_status text, p_result jsonb, p_revision jsonb, p_reply text)
returns integer language plpgsql security invoker set search_path='' as $$
declare j public.design_jobs; now_at integer; next_number integer; item jsonb; last boolean;
begin
  select * into j from public.design_jobs where id=p_job for update;
  if j.id is null or j.worker is distinct from p_worker or j.status<>'running' then return null; end if;
  if p_status not in ('done','failed') then raise exception 'INVALID_STATUS'; end if;
  if p_revision is not null then
    select current_number into now_at from public.designs where project_id=j.project_id for update;
    if now_at<>j.base_number then raise exception 'STALE_REVISION'; end if;
    select coalesce(max(number),0) into next_number from public.design_revisions where project_id=j.project_id;
    for item, last in
      select v, l from (select value v, false l, place from jsonb_array_elements(coalesce(p_revision->'drafts','[]')) with ordinality d(value, place)
        union all select p_revision, true, 1000 where p_revision ? 'model') a order by place
    loop
      next_number := next_number+1;
      insert into public.design_revisions(project_id,number,parent_number,author,message,model,report,changes,files,verdict)
        values(j.project_id,next_number,now_at,item->>'author',left(item->>'message',2000),
          item->'model',item->'report',item->'changes',coalesce(item->'files','{}'),item->'verdict');
      if last and coalesce((item->>'open')::boolean,true) then
        update public.designs set current_number=next_number, updated_at=now() where project_id=j.project_id;
      end if;
    end loop;
    update public.projects set updated_at=now() where id=j.project_id;
  end if;
  update public.design_jobs set status=p_status, result=p_result, state='{}', updated_at=now(), lease_until=null where id=p_job;
  if p_reply is not null then
    insert into public.design_messages(project_id,job_id,role,content) values(j.project_id,p_job,'assistant',left(p_reply,20000));
  end if;
  return coalesce(next_number,0);
end $$;
revoke all on function public.finish_design_job(uuid,text,text,jsonb,jsonb,text) from public,anon,authenticated;
grant execute on function public.finish_design_job(uuid,text,text,jsonb,jsonb,text) to service_role;
