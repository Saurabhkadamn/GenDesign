-- Deletes one project with everything that belongs to it, in one step.
-- It runs with the owner's rights because some of these records cannot be deleted one by one.
create function public.delete_project(p_project uuid, p_owner uuid)
returns text language plpgsql security definer set search_path='' as $$
declare work uuid[]; box text;
begin
  perform 1 from public.projects where id=p_project and owner_id=p_owner for update;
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
revoke all on function public.delete_project(uuid,uuid) from public,anon,authenticated;
grant execute on function public.delete_project(uuid,uuid) to service_role;
