"""Scheduling on private servers, where Vercel Workflow is not available.

Runs are driven by tasks inside the API process. The database stays the
authority, so run exactly one API process per environment in this mode.
"""
import asyncio
from datetime import datetime, timezone
import logging
from uuid import uuid4

from .. import db, repository as repo
from ..config import settings

log = logging.getLogger("forma.scheduler")
_tasks: set[asyncio.Task] = set()


def spawn(work):
    task = asyncio.get_running_loop().create_task(work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def every_day():
    """Vercel has a timer for the daily tasks. Here the API looks once an hour, because the server may be off at night."""
    from .. import backup
    from ..api import daily_tasks
    while True:
        try:
            if f"{datetime.now(timezone.utc):%Y-%m-%d}.json.gz" not in await backup.names():
                await daily_tasks()
        except Exception as exc:
            log.warning("daily_tasks_not_done", extra={"reason": type(exc).__name__})
        await asyncio.sleep(3600)


async def pause(run_id, worker, detail):
    from ..tracing import sanitize
    from .runs import finish
    run = await db.one("runs", {"id": f"eq.{run_id}"})
    message = ("Execution was interrupted. The last completed step and built files are saved. "
               f"Continue to resume from that point. Diagnostic: {sanitize(detail)[:1200]}")
    if run.get("harness_version", 3) >= 4:
        await db.rpc("interrupt_research_workflow", {"p_run": run_id, "p_worker": worker, "p_message": message})
    else:
        await finish(run, worker, "paused", message)


async def drive(run_id, worker, resume=None, research=False):
    """Same transitions as ``workflows.design_workflow``."""
    from ..graphs.runner import advance_graph
    generation, busy = None, 5
    try:
        for _ in range(512):
            while True:
                state = await advance_graph(run_id, worker, resume)
                if state == "busy":
                    await asyncio.sleep(busy)
                    busy = min(busy * 2, 60)
                    continue
                resume = None
                if not state.startswith("wait:"):
                    break
                fields = state.split(":")
                generation = int(fields[2]) if len(fields) > 2 else generation
                await asyncio.sleep(int(fields[1]))
            busy = 5
            if state in ("done", "waiting_input"):
                return
            if state.startswith("next:"):
                generation = int(state.split(":", 1)[1])
            elif state != "next":
                raise ValueError("Unexpected graph scheduling state")
        if research and generation is not None:
            from .research_execution import rollover
            await rollover(run_id, worker, generation)
            return
        await pause(run_id, worker, "The transition limit was reached.")
    except Exception as exc:
        log.exception("local_run_failed")
        await pause(run_id, worker, f"{type(exc).__name__}: {exc}")


async def start_run(run, resume=None):
    worker = uuid4().hex
    rows = await db.rest("runs", "PATCH", params={"id": f"eq.{run['id']}", "workflow_id": "is.null"},
                         body={"workflow_id": f"local-{worker}", "dispatch_at": repo.utcnow()})
    if rows:
        spawn(drive(run["id"], worker, resume, run.get("research_mode", False)))


async def dispatch_research_locally(run, resume=None):
    worker = uuid4().hex
    item = await db.rpc("reserve_research_dispatch", {"p_run": run["id"], "p_worker": worker, "p_resume": resume})
    if not item:
        return "not_dispatchable"
    if item["status"] != "creating" or item["worker_id"] != worker:
        return item["status"]
    identity = f"local-{worker}"
    if not await db.rpc("prepare_research_dispatch", {"p_id": item["id"], "p_worker": worker, "p_workflow": identity,
                                                      "p_metadata": {"scheduler": "local"}}):
        return "cancelled"
    spawn(drive(run["id"], worker, item["payload"].get("resume"), run.get("research_mode", False)))
    confirmed = await db.rpc("complete_research_dispatch", {"p_id": item["id"], "p_workflow": identity})
    return "dispatched" if confirmed else "not_dispatchable"


async def resume_after_restart():
    from ..studio import service
    await service.resume_after_restart()
    rows = await db.rest("runs", params={"status": "in.(queued,running)", "workflow_id": "like.local-*",
                                         "execution_environment": f"eq.{settings().environment}"})
    for run in rows:
        # The same worker identity still owns the lease and the dispatch record.
        spawn(drive(run["id"], run["workflow_id"].removeprefix("local-"), None, run.get("research_mode", False)))
