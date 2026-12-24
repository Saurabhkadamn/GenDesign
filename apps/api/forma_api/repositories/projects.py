import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException

from .. import db
from ..config import settings
from ..contracts import Snapshot
from ..tracing import sanitize

log = logging.getLogger("forma.projects")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def identifier(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise HTTPException(400, "Invalid identifier.") from None


async def owned_project(project_id: str, owner_id: str):
    """A project that this person's workspace owns."""
    rows = await db.rpc("project_for", {"p_project": identifier(project_id), "p_user": owner_id})
    if not rows:
        raise HTTPException(404, "Record not found.")
    return rows[0]


async def delete_project(project_id: str, owner_id: str) -> bool:
    """Delete a project's records, then its files. Returns False when some files could not be removed."""
    maker = (await owned_project(project_id, owner_id))["owner_id"]  # older files are filed under the person who made the project
    sandbox = await db.rpc("delete_project", {"p_project": project_id, "p_owner": owner_id})
    if sandbox:
        from ..execution import executor
        try:
            await executor().destroy(sandbox)
        except Exception:
            log.warning("project_sandbox_left")  # it also ends by itself
    done = await asyncio.gather(db.remove_folder(f"studio/{project_id}"), db.remove_folder(f"{maker}/{project_id}"),
                                return_exceptions=True)
    left = [item for item in done if isinstance(item, BaseException)]
    if left:
        log.warning("project_files_left", extra={"project": project_id})
    return not left


async def owned_run(run_id: str, owner_id: str):
    return await db.one("runs", {"id": f"eq.{identifier(run_id)}", "owner_id": f"eq.{owner_id}"})


async def load_snapshot(revision_id: str | None) -> dict:
    if not revision_id:
        return Snapshot().model_dump()
    row = await db.one("source_snapshots", {"revision_id": f"eq.{revision_id}"})
    return Snapshot.model_validate(row["snapshot"]).model_dump()


async def workspace(project_id: str, owner_id: str):
    project = await owned_project(project_id, owner_id)
    query = {"project_id": f"eq.{project_id}"}
    revisions, messages, runs, artifacts, calculations = await asyncio.gather(
        db.rest("revisions", params={**query, "order": "ordinal.desc", "limit": 100}),
        db.rest("messages", params={**query, "order": "created_at.desc,id.desc", "limit": 150}),
        db.rest("runs", params={**query, "order": "created_at.desc", "limit": 25}),
        db.rest("artifacts", params=query),
        db.rest("calculations", params={**query, "order": "created_at.desc", "limit": 100}),
    )
    events = await db.rest("run_events", params={"run_id": f"in.({','.join(r['id'] for r in runs[:3])})", "order": "id.desc", "limit": 50}) if runs else []
    calculations = [{**item, 'stale': item['stale'] or bool(item.get('candidate_hash')
        and item.get('runtime_version') != settings().runtime_version)} for item in calculations]
    from ..services.drafts import view as draft_view
    draft = (await draft_view(runs[0]) if runs and runs[0].get('harness_version',3)>=4
        and not any(r['run_id']==runs[0]['id'] for r in revisions) else None)
    return {"project": project, "revisions": revisions, "messages": list(reversed(messages)),
            "runs": runs, "artifacts": artifacts, "calculations": calculations, "events": list(reversed(events)),
            'draft':draft}


async def agent_context(project_id: str, owner_id: str, run_id: str,
                        revision_id: str | None, selected_ids: list[str]) -> dict:
    """Build a bounded, owned project memory for a new graph thread.

    A Forma run has its own checkpoint, but a project spans many runs. Fetching
    previous chat and revision evidence here prevents follow-up turns from
    starting as if the project were empty. Source remains in the snapshot,
    rather than being copied into every graph checkpoint.
    """
    project = await owned_project(project_id, owner_id)
    rows, first_rows, revision_rows, run_rows, calculation_rows = await asyncio.gather(
        db.rest("messages", params={"project_id": f"eq.{project_id}",
            "order": "created_at.desc,id.desc", "limit": 60}),
        db.rest("messages", params={"project_id": f"eq.{project_id}",
            "role": "eq.user", "order": "created_at.asc,id.asc", "limit": 1}),
        db.rest("revisions", params={"project_id": f"eq.{project_id}",
            "select": "id,ordinal,summary", "order": "ordinal.desc", "limit": 8}),
        db.rest("runs", params={"project_id": f"eq.{project_id}",
            "select": "id,status,error,created_at", "order": "created_at.desc", "limit": 6}),
        db.rest("calculations", params={"project_id": f"eq.{project_id}",
            "select": "result,reproducible,stale,created_at", "order": "created_at.desc", "limit": 4}),
    )
    previous = [row for row in reversed(rows) if row.get("run_id") != run_id]
    first_brief = next((row for row in first_rows if row.get("run_id") != run_id), None)
    recent = previous[-12:]
    if first_brief and first_brief not in recent:
        recent = [first_brief, *recent]
    # Keep the initial specification and later human decisions in explicit,
    # stable fields. A rolling dialogue is useful history, but it is too easy
    # for a delegated agent to miss the authoritative brief among repeated
    # retries and copied prompts.
    from ..project_record import all_user_messages, brief_documents
    all_messages = await all_user_messages(project_id)
    documents = await brief_documents(project_id)
    user_messages = [row for row in all_messages if row.get("run_id") != run_id]
    original_brief = first_brief.get("content", "") if first_brief else ""
    human_corrections = []
    seen_user_content = {original_brief} if original_brief else set()
    for row in user_messages:
        content = str(row.get("content", ""))
        if content and content not in seen_user_content:
            seen_user_content.add(content)
            human_corrections.append(content)
    revision = (await db.one("revisions", {"id": f"eq.{revision_id}",
        "project_id": f"eq.{project_id}"}, required=False)) if revision_id else None
    prior_runs = [row for row in run_rows if row["id"] != run_id]
    events = (await db.rest("run_events", params={"run_id": f"eq.{prior_runs[0]['id']}",
        "select": "kind,stage,message", "order": "id.desc", "limit": 8})) if prior_runs else []
    validation = revision.get("validation") if revision else None
    report = validation if isinstance(validation, dict) else {}
    measurements = report.get("components") if isinstance(report.get("components"), dict) else {}
    # Inspection can be large. Keep only the latest claims relevant to a
    # conversational answer; the candidate snapshot remains available to tools.
    return sanitize({
        "project": {"id": project_id, "name": project.get("name")},
        "authoritativeInputs": {
            "originalBrief": original_brief,
            "humanCorrections": human_corrections,
            "sourceMessages": [{"id": row.get("id"), "content": row.get("content", "")} for row in all_messages]
                + [{'id':row['id'],'content':row['body']['content'][:240],
                    'title':row['body']['title'],'characters':len(row['body']['content']),
                    'requiresRetrieval':True} for row in documents],
            'historyStatus':'All available stored user messages and brief references. Messages overwritten by older software cannot be reconstructed; do not invent missing history.',
            "retrievalTool": "read_project_records",
            "instruction": ("Treat originalBrief as the original design specification and apply humanCorrections "
                "in order. Do not ask again for supplied values. If a human explicitly permits assumptions or "
                "unverified items, proceed with a labeled draft rather than pausing for those items."),
        },
        "previousMessages": [{"role": row["role"], "content": row["content"][:12000]}
                             for row in recent],
        "revision": ({"id": revision["id"], "summary": revision.get("summary"),
            "manifest": revision.get("manifest"),
            "requirements": report.get("requirements", []),
            "allRequirementsVerified": report.get("allRequirementsVerified", False),
            "componentMeasurements": {cid: {key: facts[key] for key in ("dimensions", "solids", "valid")
                if key in facts} for cid, facts in measurements.items()
                if isinstance(facts, dict)},
            "inspection": {key: report.get("inspection", {}).get(key)
                for key in ("bounds", "components", "configurations")
                if isinstance(report.get("inspection"), dict) and key in report["inspection"]}}
            if revision else None),
        "selectedIds": selected_ids,
        "recentRevisions": revision_rows,
        "recentRuns": prior_runs[:5],
        "latestRunEvents": list(reversed(events)),
        "calculations": calculation_rows,
    })


async def event(run_id: str, message: str, *, kind="status", stage=None, attempt=None, elapsed_ms=None):
    from ..services.runs import lease_context
    lease = lease_context.get()
    if lease and lease['run_id'] == run_id:
        await db.rpc('append_research_event', {
            'p_run': run_id, 'p_worker': lease['worker'],
            'p_generation': lease['generation'], 'p_kind': kind,
            'p_message': message, 'p_stage': stage, 'p_attempt': attempt,
            'p_elapsed_ms': elapsed_ms,
        })
        return
    await db.insert("run_events", {"run_id": run_id, "kind": kind, "message": message,
                                  "stage": stage, "attempt": attempt, "elapsed_ms": elapsed_ms})


async def signed_artifact(artifact_id: str, owner_id: str):
    artifact = await db.one("artifacts", {"id": f"eq.{identifier(artifact_id)}"})
    await owned_project(artifact["project_id"], owner_id)
    result = await db.storage(f"object/sign/cad-private/{db.object_path(artifact['storage_path'])}", "POST", body={"expiresIn": 120})
    url = result.get("signedURL", result.get("signedUrl"))
    return {"url": url if url.startswith("https://") else settings().supabase_url + "/storage/v1" + url}
