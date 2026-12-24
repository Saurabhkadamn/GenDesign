"""Runs design jobs: rebuild, compare, simulate, export, inspect and chat.

Every job is a row in the database. A job moves one bounded step at a time and
saves its state after each step, so it survives a restart and fits inside a
hosted function's time limit.
"""
import asyncio
import hashlib
import logging
import mimetypes
import os
from uuid import uuid4

from fastapi import HTTPException

from .. import alerts, db
from ..config import settings
from ..execution import ExecutionFailure, SandboxExpired, executor
from . import model as rules

log = logging.getLogger("forma.studio")


def cad_seconds() -> int:
    """Time for one rebuild, export or simulation. A hosted function must end within 300 seconds; your own server may take longer."""
    try:
        wanted = int(os.getenv("FORMA_CAD_SECONDS") or 240)
    except ValueError:
        wanted = 240
    return min(max(wanted, 60), 7200) if settings().executor == "local" else 240
TYPES = {"glb": "model/gltf-binary", "json": "application/json", "step": "model/step", "stl": "model/stl", "3mf": "model/3mf"}
VIEW_FILES, TEXT_FILES = ("preview.glb", "topology.json"), (".txt", ".md")
_tasks: dict[str, asyncio.Task] = {}


# ---- reading ---------------------------------------------------------------
async def current(project_id, number=None):
    """The open revision, or an empty design."""
    if number is None:
        design = await db.one("designs", {"project_id": f"eq.{project_id}"}, required=False)
        number = design["current_number"] if design else 0
    if not number:
        return {"number": 0, "model": rules.empty(), "report": None, "files": {}, "changes": None}
    row = await db.one("design_revisions", {"project_id": f"eq.{project_id}", "number": f"eq.{number}"})
    return {**row, "model": {**rules.empty(), **row["model"]}}  # a design saved before a section existed simply has none of it


async def links(files):
    """Short-lived links for {name: path}, asked for together. Files the page draws itself keep their type; the rest download."""
    if not files:
        return {}
    shown = ("preview.glb", "topology.json", "study-view.json", "drawings.json")
    rows = await db.storage("object/sign/cad-private", "POST", body={"expiresIn": 600, "paths": list(files.values())})
    signed = {row["path"]: row.get("signedURL") for row in rows}
    if any(not signed.get(path) for path in files.values()):
        raise HTTPException(503, "Some files of this design could not be opened. Try again.")
    return {name: public_storage(signed[path]) + ("" if name in shown else f"&download={name}") for name, path in files.items()}


def public_storage(url):
    return url if url.startswith("https://") else settings().storage_url + "/storage/v1" + url


async def upload_ticket(project_id, name, size, kind):
    """The browser sends the file straight to private storage; the API never holds it."""
    suffix = kind.lower()
    stored = f"{uuid4().hex}{suffix}"
    row = (await db.insert("design_files", {"project_id": project_id, "name": name, "stored_name": stored, "bytes": size}))[0]
    result = await db.storage("object/upload/sign/cad-private/" + db.object_path(file_path(project_id, stored)), "POST", body={})
    return {"id": row["id"], "uploadUrl": public_storage(result["url"])}


def file_path(project_id, stored):
    return f"studio/{project_id}/uploads/{stored}"


# ---- isolated CAD ----------------------------------------------------------
async def run_cad(job, request, files=()):
    """One isolated CAD request. Returns (result, function that reads a result file)."""
    project_id, ex = job["project_id"], executor()
    design = await db.one("designs", {"project_id": f"eq.{project_id}"})
    staged = {}
    for stored in files:
        row = await db.one("design_files", {"stored_name": f"eq.{stored}", "project_id": f"eq.{project_id}"}, required=False)
        if not row:
            raise rules.EditError(f"The file '{stored}' is not part of this project.")
        staged["uploads/" + stored] = await db.storage_bytes(file_path(project_id, stored))
    scope = hashlib.sha256(f"forma-studio:{project_id}".encode()).hexdigest()[:32]
    staged["studio.json"] = to_json({**request, "cacheScope": scope})
    staged["identity.json"] = to_json({"runtime": settings().runtime_version})
    # The name carries the engine version, so a machine started before an update is never used after it.
    engine = hashlib.sha256(settings().runtime_version.encode()).hexdigest()[:8]
    prefix = f"forma-studio-{project_id.replace('-', '')[:20]}-{engine}-"
    name = design["sandbox"] if (design["sandbox"] or "").startswith(prefix) else None
    for attempt in (1, 2):
        if not name:
            name = prefix + uuid4().hex[:8]
            await ex.create(name)
            await db.update("designs", {"sandbox": name}, project_id=project_id)
        try:
            await ex.stage(name, staged)
            receipt = await ex.execute(name, "studio", cad_seconds())
            break
        except SandboxExpired:
            name = None
            if attempt == 2:
                raise
    if receipt["exitCode"]:
        # The process is gone, so say which feature was being built when it stopped.
        lines = [x for x in receipt.get("diagnostic", "").splitlines() if x.startswith("Forma feature: ")]
        where = f" while building '{lines[-1][15:]}'" if lines else ""
        log.warning("studio_worker_failed", extra={"job": job["id"], "exit_code": receipt["exitCode"]})
        reason = "took too long" if receipt.get("timedOut") else "stopped unexpectedly"
        return {"status": "failed", "message": f"The geometry engine {reason}{where}. The design was not changed.",
                "files": [], "diagnostic": receipt.get("diagnostic", "")[-1500:]}, None
    import json

    async def read(filename):
        return await ex.read(name, filename)
    return json.loads(await read("studio-result.json")), read


def to_json(value):
    import json
    return json.dumps(value, allow_nan=False).encode()


async def keep(job, result, read):
    """Copy result files to private storage. Returns {name: path}."""
    async def one(item):
        path = f"studio/{job['project_id']}/{job['id']}/{item['name']}"
        kind = TYPES.get(item["name"].rsplit(".", 1)[-1]) or mimetypes.guess_type(item["name"])[0] or "application/octet-stream"
        await db.storage("object/cad-private/" + db.object_path(path), "POST", content=await read(item["name"]), content_type=kind)
        return item["name"], path
    return dict(await asyncio.gather(*(one(i) for i in result.get("files", []))))


def report_of(result):
    return {k: v for k, v in result.items() if k not in ("changes", "files", "status")}


async def evaluate(job, before, after):
    """Rebuild a changed design and compare it with the saved report of the open one."""
    request = {"action": "evaluate", "model": after}
    if before:
        request["before"] = before
    return await run_cad(job, request, rules.files_used(after))


# ---- jobs ------------------------------------------------------------------
async def start(project_id, owner, kind, request):
    job = await db.rpc("start_design_job", {"p_project": project_id, "p_owner": owner, "p_kind": kind,
                                            "p_request": request, "p_environment": settings().environment})
    try:
        await launch(job)
    except Exception:
        await db.update("design_jobs", {"status": "failed", "result": {"message": "The job could not be started. Try again."}},
                        id=job, status="queued")
        raise
    return job


async def launch(job_id):
    if settings().executor == "local":
        task = asyncio.get_running_loop().create_task(drive(job_id))
        _tasks[job_id] = task
        task.add_done_callback(lambda _: _tasks.pop(job_id, None))
        return
    from vercel import workflow
    from ..workflows import studio_workflow
    await workflow.start(studio_workflow, job_id=job_id, worker=uuid4().hex)


async def drive(job_id, worker=None):
    """In-process scheduler for private servers. Hosted runs use Vercel Workflow."""
    worker = worker or uuid4().hex
    while (now := await advance(job_id, worker)) != "done":
        if now.startswith("wait:"):
            await asyncio.sleep(int(now[5:]))


async def resume_after_restart():
    """Private servers: a job left running by a stopped API continues from its saved step."""
    rows = await db.rest("design_jobs", params={"status": "in.(queued,running)", "environment": f"eq.{settings().environment}",
                                                "select": "id"})
    for row in rows:
        await db.update("design_jobs", {"status": "queued", "worker": None}, id=row["id"])
        await launch(row["id"])


async def advance(job_id, worker):
    """One bounded step. Returns 'next' or 'done'."""
    if not await db.rpc("claim_design_job", {"p_job": job_id, "p_worker": worker, "p_environment": settings().environment}):
        return "done"
    job = await db.one("design_jobs", {"id": f"eq.{job_id}"})
    try:
        if job["kind"] == "chat":
            from .agent import step
            outcome = await step(job)
        else:
            outcome = await STEPS[job["kind"]](job)
    except rules.EditError as exc:
        outcome = failed(str(exc))
    except ExecutionFailure as exc:
        outcome = failed(str(exc))
    except Exception as exc:
        from ..models import ModelFailure
        if isinstance(exc, ModelFailure):
            outcome = stopped(job, str(exc))
        elif isinstance(exc, HTTPException) and exc.status_code in (402, 403):  # a limit of the plan was reached
            outcome = stopped(job, str(exc.detail))
        else:
            log.exception("studio_job_failed")
            await alerts.report(f"design job: {job['kind']}", type(exc).__name__)
            outcome = stopped(job, "The job stopped because of an internal error.")
    if outcome.get("state") is not None:
        saved = await db.rpc("save_design_job", {"p_job": job_id, "p_worker": worker, "p_state": outcome["state"],
                                                 "p_progress": outcome.get("progress")})
        return "done" if not saved else f"wait:{int(outcome['wait'])}" if outcome.get("wait") else "next"
    await finish(job, worker, outcome)
    return "done"


async def finish(job, worker, outcome):
    reply = outcome.get("reply")
    if job["kind"] == "chat" and outcome["status"] == "failed":
        reply = outcome["result"]["message"]
    await db.rpc("finish_design_job", {"p_job": job["id"], "p_worker": worker, "p_status": outcome["status"],
                                       "p_result": outcome["result"], "p_revision": outcome.get("revision"), "p_reply": reply})


def stopped(job, reason):
    from .agent import rescued
    outcome = rescued(job["state"], reason) if job["kind"] == "chat" else None
    usage = job["state"].get("usage")
    return outcome or failed(f"{reason} The design was not changed.", **({"usage": usage} if usage else {}))


def abandoned(job):
    """Every step reports within six minutes, so after eight nobody is working on it."""
    if job["id"] in _tasks:
        return False
    from datetime import datetime, timedelta, timezone
    return datetime.fromisoformat(job["updated_at"].replace("Z", "+00:00")) < datetime.now(timezone.utc) - timedelta(minutes=8)


async def release(job_id):
    """End a job whose host stopped, so the project is never locked by it."""
    job = await db.one("design_jobs", {"id": f"eq.{job_id}"})
    if job["status"] == "queued":
        await db.rest("design_jobs", "PATCH", params={"id": f"eq.{job_id}", "status": "eq.queued"},
                      body={"status": "failed", "result": {"message": "The job could not be started. Try again."}})
    elif job["status"] == "running":
        await finish(job, job["worker"], stopped(job, "The server stopped during this job."))


def failed(message, **extra):
    return {"status": "failed", "result": {"message": message, **extra}}


async def change(job, save):
    """A person's own edit from the feature tree or parameter table."""
    base, request = await current(job["project_id"], job["base_number"]), job["request"]
    after = rules.apply(base["model"], request["operations"])
    result, read = await evaluate(job, base["report"], after)
    if result["status"] != "done":
        return failed(result["message"])
    files = await keep(job, result, read)
    outcome = {"status": "done", "result": {"changes": result.get("changes"), "report": report_of(result), "files": files}}
    if save:
        outcome["revision"] = {"author": "user", "message": request.get("message") or "Edited the design", "model": after,
                               "report": report_of(result), "changes": result.get("changes"), "files": files}
        outcome["result"] = {"changes": result.get("changes")}
    return outcome


async def simulate(job):
    base = await current(job["project_id"], job["base_number"])
    index = rules.find(base["model"]["studies"], "id", job["request"]["study"], "study")
    study = {**base["model"]["studies"][index], **({"quality": job["request"]["quality"]} if job["request"].get("quality") else {})}
    result, read = await run_cad(job, {"action": "simulate", "model": base["model"], "study": study}, rules.files_used(base["model"]))
    if result["status"] != "done":
        return failed(result["message"])
    return {"status": "done", "result": {"study": result["study"], "files": await keep(job, result, read)}}


async def export(job):
    base = await current(job["project_id"], job["base_number"])
    result, read = await run_cad(job, {"action": "export", "model": base["model"], "formats": job["request"]["formats"],
                                       "name": job["request"]["name"]}, rules.files_used(base["model"]))
    if result["status"] != "done":
        return failed(result["message"])
    return {"status": "done", "result": {"exports": result["exports"], "files": await keep(job, result, read)}}


def titled(request, model):
    return {"action": "draw", "model": model, "name": request.get("name") or "Design"}


async def draw(job):
    """Measure and draw the sheets, and save them with the version they belong to."""
    base, sheets = await current(job["project_id"], job["base_number"]), job["request"]["sheets"]
    after = rules.check({**rules.empty(), **base["model"], "drawings": sheets})
    result, read = await run_cad(job, titled(job["request"], after), rules.files_used(after))
    if result["status"] != "done":
        return failed(result["message"])
    kept = {name: path for name, path in base["files"].items() if name in VIEW_FILES}
    return {"status": "done", "result": {"sheets": result["sheets"]},
            "revision": {"author": "user", "message": "Updated the drawings", "model": after, "report": base["report"], "changes": None,
                         "files": {**kept, **await keep(job, result, read)}}}


def readable(data):
    """The words of a text brief, whatever program saved it."""
    if b"\0" in data[:2000] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise rules.EditError("This file is not plain text.")
    for encoding in (("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252")):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise rules.EditError("This file is not plain text.")


async def inspect(job):
    row = await db.one("design_files", {"id": f"eq.{job['request']['file']}", "project_id": f"eq.{job['project_id']}"})
    if row["stored_name"].endswith(TEXT_FILES):
        try:
            text = readable(await db.storage_bytes(file_path(job["project_id"], row["stored_name"])))
            summary = {"kind": "text", "usable": bool(text.strip()), "characters": len(text)}
        except rules.EditError as exc:
            summary = {"usable": False, "message": str(exc)}
        await db.update("design_files", {"summary": summary}, id=row["id"])
        return {"status": "done", "result": {"file": row["id"], "summary": summary}}
    result, _ = await run_cad(job, {"action": "inspect_file", "file": row["stored_name"]}, [row["stored_name"]])
    if result["status"] != "done":
        await db.update("design_files", {"summary": {"usable": False, "message": result["message"]}}, id=row["id"])
        return failed(result["message"])
    summary = {k: v for k, v in result.items() if k not in ("files", "seconds", "status")}
    await db.update("design_files", {"summary": summary}, id=row["id"])
    return {"status": "done", "result": {"file": row["id"], "summary": summary}}


STEPS = {"evaluate": lambda job: change(job, True), "preview": lambda job: change(job, False), "simulate": simulate,
         "export": export, "inspect": inspect, "draw": draw}
