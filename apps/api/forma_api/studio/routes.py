"""HTTP routes of the Design Studio."""
import asyncio
import re
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import db, repository as repo
from ..brand import PRODUCT
from ..providers.openrouter import select_config
from ..security import require_profile, same_origin
from . import model as rules, service

router = APIRouter(prefix="/api/studio")
FORMATS = ("step", "step242", "iges", "brep", "stl", "3mf", "obj", "glb", "flat_dxf", "views_dxf")
OPENS = (".step", ".stp", ".iges", ".igs", ".brep", ".stl", ".obj", ".ply", ".off", ".3mf", ".glb", ".dxf", ".pdf",
         ".png", ".jpg", ".jpeg", ".webp", *service.TEXT_FILES)
MAX_UPLOAD = 40 * 1024 * 1024


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Edit(Body):
    base: int = Field(ge=0)
    operations: list[dict[str, Any]] = Field(min_length=1, max_length=200)
    message: str = Field(default="", max_length=500)
    preview: bool = False


class Chat(Body):
    base: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=20000)
    selection: list[dict[str, Any]] = Field(default=[], max_length=20)


class Simulate(Body):
    base: int = Field(ge=0)
    study: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]
    quality: Literal["fast", "normal", "fine"] | None = None


class Export(Body):
    base: int = Field(ge=0)
    formats: list[Literal[FORMATS]] = Field(min_length=1, max_length=len(FORMATS))


class Draw(Body):
    base: int = Field(ge=1)
    sheets: list[dict[str, Any]] = Field(min_length=1, max_length=rules.MAX_SHEETS)


class Upload(Body):
    name: str = Field(min_length=1, max_length=200)
    bytes: int = Field(gt=0, le=MAX_UPLOAD)


class Open(Body):
    base: int = Field(ge=0)
    number: int = Field(ge=0)


async def enter(project_id, request, response, write=False):
    if write:
        same_origin(request)
    response.headers["Cache-Control"] = "private, no-store"
    profile = await require_profile(request, response)
    project_id = repo.identifier(project_id)
    project = await repo.owned_project(project_id, profile["id"])
    if write and profile.get("is_public_demo"):
        raise HTTPException(403, "Design Studio changes are not enabled for the shared demo account.")
    return project, profile


@router.get("/catalog")
async def catalog(request: Request, response: Response):
    await require_profile(request, response)
    return {**rules.CATALOG, "opens": OPENS, "exports": FORMATS}


@router.get("/{project_id}")
async def read(project_id: str, request: Request, response: Response):
    project, _ = await enter(project_id, request, response)
    key = project["id"]
    mine = {"project_id": f"eq.{key}"}
    revision, history, messages, files, jobs, models = await asyncio.gather(
        service.current(key),
        db.rest("design_revisions", params={**mine, "order": "number.desc", "limit": "100",
                                            "select": "number,parent_number,author,message,changes,verdict,created_at"}),
        db.rest("design_messages", params={**mine, "order": "id.desc", "limit": "100"}),
        db.rest("design_files", params={**mine, "order": "created_at.desc", "limit": "100"}),
        db.rest("design_jobs", params={**mine, "order": "created_at.desc", "limit": "30",
                                       "select": "id,kind,status,progress,base_number,request,result,created_at,updated_at"}),
        db.rest("model_configs", params={"role": "in.(cad,coordinator)", "select": "role,active,tested_at"}))
    for stale in [j for j in jobs if j["status"] in ("queued", "running") and service.abandoned(j)]:
        await service.release(stale["id"])
        return await read(project_id, request, response)
    view = await service.links(revision["files"])
    return {"project": {"id": key, "name": project["name"]}, "number": revision["number"], "model": revision["model"],
            "report": revision["report"], "changes": revision["changes"], "view": view, "history": history,
            "messages": messages[::-1], "files": files, "aiReady": bool(select_config(models, "cad")), "active": next((j for j in jobs if j["status"] in ("queued", "running")), None),
            "studies": [j for j in jobs if j["kind"] == "simulate" and j["status"] == "done"]}


@router.post("/{project_id}/edits", status_code=202)
async def edit(project_id: str, data: Edit, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    revision = await service.current(project["id"])
    try:
        rules.apply(revision["model"], data.operations)  # quick answer for simple mistakes
    except rules.EditError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"job": await service.start(project["id"], profile["id"], "preview" if data.preview else "evaluate",
                                       data.model_dump(exclude={"preview"}))}


@router.post("/{project_id}/chat", status_code=202)
async def chat(project_id: str, data: Chat, request: Request, response: Response):
    from .. import models
    project, profile = await enter(project_id, request, response, write=True)
    await models.configuration("cad")
    return {"job": await service.start(project["id"], profile["id"], "chat", data.model_dump())}


@router.post("/{project_id}/simulate", status_code=202)
async def simulate(project_id: str, data: Simulate, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    return {"job": await service.start(project["id"], profile["id"], "simulate", data.model_dump())}


@router.post("/{project_id}/drawings", status_code=202)
async def drawings(project_id: str, data: Draw, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    revision = await service.current(project["id"])
    try:
        rules.check({**rules.empty(), **revision["model"], "drawings": data.sheets})
    except rules.EditError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"job": await service.start(project["id"], profile["id"], "draw", {**data.model_dump(), "name": project["name"]})}


@router.post("/{project_id}/exports", status_code=202)
async def export(project_id: str, data: Export, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", project["name"]).strip("-")[:40]
    name = name if name and name[0].isalpha() else "design"
    return {"job": await service.start(project["id"], profile["id"], "export", {**data.model_dump(), "name": name})}


@router.post("/{project_id}/files", status_code=201)
async def add_file(project_id: str, data: Upload, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    found = await db.rpc("workspace_state", {"p_user": profile["id"]})
    most = found["plan"]["storage_mb"]
    if most is not None and found["used"]["storageMb"] + data.bytes / 1048576 > most:
        raise HTTPException(402, "Your plan has no room for this file. Delete a project, or open Settings to see the plans.")
    suffix = PurePosixPath(data.name.replace("\\", "/")).suffix.lower()
    if suffix not in OPENS:
        raise HTTPException(415, f"{PRODUCT} cannot open {suffix or 'this file'} directly. In the program that made it, save the "
                                 "part as STEP (3D) or DXF (2D), then upload that file.")
    return await service.upload_ticket(project["id"], PurePosixPath(data.name.replace("\\", "/")).name, data.bytes, suffix)


@router.post("/{project_id}/files/{file_id}/inspect", status_code=202)
async def inspect_file(project_id: str, file_id: str, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    return {"job": await service.start(project["id"], profile["id"], "inspect", {"file": repo.identifier(file_id)})}


@router.post("/{project_id}/open")
async def open_revision(project_id: str, data: Open, request: Request, response: Response):
    project, profile = await enter(project_id, request, response, write=True)
    await db.rpc("open_design_revision", {"p_project": project["id"], "p_owner": profile["id"], "p_base": data.base,
                                          "p_number": data.number})
    return {"number": data.number}


@router.get("/{project_id}/jobs/{job_id}")
async def job(project_id: str, job_id: str, request: Request, response: Response):
    project, _ = await enter(project_id, request, response)
    row = await db.one("design_jobs", {"id": f"eq.{repo.identifier(job_id)}", "project_id": f"eq.{project['id']}",
                                       "select": "id,kind,status,progress,base_number,request,result,created_at"})
    files = (row["result"] or {}).get("files") or {}
    row["links"] = await service.links(files)
    return row


@router.post("/{project_id}/jobs/{job_id}/cancel")
async def cancel(project_id: str, job_id: str, request: Request, response: Response):
    """Stop now. A chat keeps its last working version, as it does when it stops for any other reason."""
    project, _ = await enter(project_id, request, response, write=True)
    row = await db.one("design_jobs", {"id": f"eq.{repo.identifier(job_id)}", "project_id": f"eq.{project['id']}"}, required=False)
    if row and row["kind"] == "chat" and row["status"] == "running" and row["state"].get("saved"):
        kept = await service.finish(row, row["worker"], service.stopped(row, "You stopped this request."))
    else:
        kept = False
    rows = kept or await db.rest("design_jobs", "PATCH", params={"id": f"eq.{repo.identifier(job_id)}", "project_id": f"eq.{project['id']}",
                         "status": "in.(queued,running)"}, body={"status": "cancelled", "state": {}})
    if rows and row and not kept:
        await service.forget(row, [*row["state"].get("made", []), *row["state"].get("trash", [])])
    if rows:
        design = await db.one("designs", {"project_id": f"eq.{project['id']}"})
        if design["sandbox"]:
            try:
                await service.executor().cancel(design["sandbox"])
            except Exception:  # the job row is already cancelled; its result will be ignored
                service.log.warning("studio_cancel_incomplete")
    return {"ok": True}
