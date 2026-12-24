"""Self sign-up, company workspaces and their plans. The database enforces every limit."""
import base64
import hashlib
import logging
import os
import secrets
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field

from . import db
from .config import settings
from .contracts import Contract
from .repositories import projects as repo
from .security import clear_session, require_profile, same_origin, set_session, signed_in

router = APIRouter(prefix="/api")
VERIFIER = "forma_signin"
log = logging.getLogger("forma.accounts")
Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
Password = Annotated[str, Field(min_length=12, max_length=128)]
Code = Annotated[str, Field(pattern=r"^\s*\d{6,10}\s*$")]
Name = Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
Token = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{20,80}$")]


class SignUp(Contract):
    email: Email
    password: Password
    invite: Token | None = None


class Address(Contract):
    email: Email


class Confirm(Contract):
    email: Email
    code: Code


class Reset(Confirm):
    password: Password


class Setup(Contract):
    name: Name
    company: Name | None = None
    invite: Token | None = None


class Rename(Contract):
    name: Name


class Invited(Contract):
    invite: Token


class Leave(Contract):
    email: Email


class Change(Contract):
    plan: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")] | None = None
    active: bool | None = None


class Plan(Contract):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    price_usd: Annotated[float, Field(ge=0, le=100000)]
    ai_usd: Annotated[float, Field(ge=0, le=100000)] | None
    cad_jobs: Annotated[int, Field(ge=0, le=10_000_000)] | None
    projects: Annotated[int, Field(ge=0, le=1_000_000)] | None
    members: Annotated[int, Field(ge=1, le=100_000)] | None
    storage_mb: Annotated[int, Field(ge=0, le=100_000_000)] | None
    product_id: Annotated[str, Field(pattern=r"^[\w-]{1,100}$")] | None = None
    for_sale: bool


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def google_ready() -> bool:
    return os.getenv("FORMA_GOOGLE_SIGN_IN", "").lower() == "true"


def public_site() -> bool:
    """The website for visitors. Without a setting it is shown only on the hosted version, which runs on Vercel."""
    return (os.getenv("FORMA_PUBLIC_SITE") or str(os.getenv("VERCEL") == "1")).lower() == "true"


async def signups_open() -> bool:
    row = await db.one("app_settings", {"id": "eq.true"})
    return bool(row["settings"].get("signupsOpen"))


async def invitation(token: str | None) -> dict | None:
    if not token:
        return None
    row = await db.one("workspace_invites", {"token_hash": f"eq.{digest(token)}", "expires_at": f"gt.{repo.utcnow()}"}, required=False)
    if not row:
        raise HTTPException(403, "This invitation has expired or was already used. Ask for a new one.")
    return row


async def ask_auth(path, body, message):
    """The sign-in service answers with one plain sentence, never with its own details."""
    try:
        return await db.auth(path, method="POST", body=body)
    except HTTPException:
        raise HTTPException(400, message) from None


# ---- signing up ------------------------------------------------------------
@router.get("/auth/options")
async def options():
    if not settings().configured:
        return {"signups": False, "google": False, "public": False, "plans": []}
    public = public_site()
    return {"signups": await signups_open(), "google": google_ready(), "public": public, "plans": await price_list() if public else []}


async def price_list() -> list[dict]:
    rows = [r for r in await db.rest("plans", params={"order": "sort.asc"}) if r["for_sale"] or r["id"] == "trial"]
    trial = next((r["ai_usd"] for r in rows if r["id"] == "trial"), None)
    shown = ("id", "name", "price_usd", "renews", "projects", "members", "cad_jobs", "storage_mb")
    # Visitors see how much AI use a plan has compared with the trial, not what it costs us.
    return [{**{key: r[key] for key in shown}, "ai_times": round(r["ai_usd"] / trial) if trial and r["ai_usd"] is not None else None} for r in rows]


@router.post("/auth/invitation")
async def read_invitation(data: Invited, request: Request):
    same_origin(request)
    row = await invitation(data.invite)
    workspace = await db.one("workspaces", {"id": f"eq.{row['workspace_id']}"})
    return {"workspace": workspace["name"], "email": row["email"]}


@router.post("/auth/signup")
async def sign_up(data: SignUp, request: Request, response: Response):
    same_origin(request)
    invited = await invitation(data.invite)
    if invited and invited["email"] != data.email.lower():
        raise HTTPException(403, "This invitation belongs to another email address.")
    if not invited and not await signups_open():
        raise HTTPException(403, "New accounts are not open yet.")
    result = await ask_auth("signup", {"email": data.email, "password": data.password},
                            "The account could not be created. Check the address, or wait a few minutes and try again.")
    if result.get("access_token"):  # this server does not ask people to confirm their address
        set_session(response, result)
        return {"next": "setup"}
    return {"next": "code"}


@router.post("/auth/verify")
async def verify(data: Confirm, request: Request, response: Response):
    same_origin(request)
    set_session(response, await ask_auth("verify", {"type": "email", "email": data.email, "token": data.code.strip()},
                                         "This code is wrong or has expired. Ask for a new one."))
    return {"next": "setup"}


@router.post("/auth/resend")
async def resend(data: Address, request: Request):
    same_origin(request)
    await ask_auth("resend", {"type": "signup", "email": data.email}, "The email could not be sent. Wait a few minutes and try again.")
    return {"ok": True}


@router.post("/auth/recover")
async def recover(data: Address, request: Request):
    same_origin(request)
    await ask_auth("recover", {"email": data.email}, "The email could not be sent. Wait a few minutes and try again.")
    return {"ok": True}  # the same answer for unknown addresses


@router.post("/auth/reset")
async def reset(data: Reset, request: Request, response: Response):
    same_origin(request)
    session = await ask_auth("verify", {"type": "recovery", "email": data.email, "token": data.code.strip()},
                             "This code is wrong or has expired. Ask for a new one.")
    await db.auth("user", method="PUT", token=session["access_token"], body={"password": data.password})
    await db.update("profiles", {"must_change_password": False}, id=session["user"]["id"])
    set_session(response, session)
    return {"ok": True}


def home(request: Request) -> str:
    """Only addresses set by the administrator may receive a sign-in."""
    allowed = settings().origins
    host = request.headers.get("host", "")
    return next((o for o in allowed if o.split("://", 1)[-1] == host), allowed[0])


@router.get("/auth/google")
async def google(request: Request):
    if not google_ready():
        raise HTTPException(404, "Google sign-in is not set up.")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urlencode({"provider": "google", "redirect_to": home(request) + "/api/auth/callback",
                       "code_challenge": challenge, "code_challenge_method": "s256"})
    answer = RedirectResponse(f"{settings().supabase_url}/auth/v1/authorize?{query}", status_code=302)
    # Only the browser that started the sign-in can finish it.
    answer.set_cookie(VERIFIER, verifier, httponly=True, secure=settings().secure_cookies, samesite="lax", max_age=600, path="/api/auth")
    return answer


@router.get("/auth/callback")
async def callback(request: Request, code: str = ""):
    verifier, answer = request.cookies.get(VERIFIER), RedirectResponse(home(request) + "/", status_code=302)
    answer.delete_cookie(VERIFIER, path="/api/auth")
    try:
        if not code or not verifier:
            raise HTTPException(400)
        set_session(answer, await db.auth("token?grant_type=pkce", method="POST", body={"auth_code": code, "code_verifier": verifier}))
    except HTTPException:
        answer.headers["location"] = home(request) + "/?signin=failed"
    return answer


def confirmed(user: dict) -> bool:
    return bool(user.get("email") and (user.get("email_confirmed_at") or user.get("confirmed_at")))


@router.post("/auth/workspace", status_code=201)
async def make_workspace(data: Setup, request: Request, response: Response):
    """The last step of a new account: a workspace of its own, or the one it was invited to."""
    same_origin(request)
    user, _ = await signed_in(request, response)
    if not confirmed(user):
        raise HTTPException(403, "Confirm your email address first.")
    person = {"p_user": user["id"], "p_email": user["email"], "p_name": data.name.strip()}
    if data.invite:
        await db.rpc("join_workspace", {**person, "p_token_hash": digest(data.invite)})
    else:
        if not await signups_open():
            raise HTTPException(403, "New accounts are not open yet.")
        await db.rpc("create_workspace", {**person, "p_company": (data.company or data.name).strip(), "p_plan": "trial"})
    return {"ok": True}


# ---- the workspace ---------------------------------------------------------
async def state(user_id: str) -> dict:
    return await db.rpc("workspace_state", {"p_user": user_id})


async def member(request: Request, response: Response, write=False) -> dict:
    if write:
        same_origin(request)
    profile = await require_profile(request, response)
    if write and profile.get("is_public_demo"):
        raise HTTPException(403, "The shared demo account cannot change its workspace.")
    return profile


@router.get("/workspace")
async def read_workspace(request: Request, response: Response):
    profile = await member(request, response)
    return await state(profile["id"])


async def owned(profile: dict) -> dict:
    found = await state(profile["id"])
    if found["role"] != "owner":
        raise HTTPException(403, "Only the owner of the workspace can do this.")
    return found


@router.post("/workspace")
async def rename(data: Rename, request: Request, response: Response):
    found = await owned(await member(request, response, write=True))
    await db.update("workspaces", {"name": data.name.strip()}, id=found["id"])
    return {"ok": True}


@router.post("/workspace/invites", status_code=201)
async def invite(data: Address, request: Request, response: Response):
    """The link is shown once and only its fingerprint is stored. The owner sends it; no email service is needed."""
    profile = await member(request, response, write=True)
    token = secrets.token_urlsafe(24)
    await db.rpc("invite_member", {"p_user": profile["id"], "p_email": data.email, "p_token_hash": digest(token)})
    return {"link": f"{home(request)}/?invite={token}"}


@router.delete("/workspace/invites/{invite_id}")
async def cancel_invite(invite_id: str, request: Request, response: Response):
    found = await owned(await member(request, response, write=True))
    await db.rest("workspace_invites", "DELETE", params={"id": f"eq.{repo.identifier(invite_id)}", "workspace_id": f"eq.{found['id']}"})
    return {"ok": True}


@router.delete("/workspace/members/{user_id}")
async def remove(user_id: str, request: Request, response: Response):
    profile = await member(request, response, write=True)
    await db.rpc("remove_member", {"p_user": profile["id"], "p_member": repo.identifier(user_id)})
    return {"ok": True}


@router.post("/workspace/join")
async def join(data: Invited, request: Request, response: Response):
    """For a person who already has an account."""
    profile = await member(request, response, write=True)
    await db.rpc("join_workspace", {"p_user": profile["id"], "p_email": profile["email"], "p_name": profile["display_name"],
                                    "p_token_hash": digest(data.invite)})
    return {"ok": True}


@router.delete("/account")
async def leave(data: Leave, request: Request, response: Response):
    """Closes the account for good. An owner's workspace and projects are deleted; what a member made stays with the workspace."""
    same_origin(request)
    user, _ = await signed_in(request, response)
    if data.email.strip().lower() != str(user.get("email", "")).lower():
        raise HTTPException(400, "Type the email address of this account.")
    if await db.one("profiles", {"id": f"eq.{user['id']}"}, required=False):  # none is left when only the last step failed before
        profile = await member(request, response, write=True)
        close = {"p_user": profile["id"]}
        if await db.rpc("close_account", {**close, "p_check": True}) == "owner":
            for project in await db.rpc("projects_for", {"p_user": profile["id"]}):
                if not await repo.delete_project(project["id"], profile["id"]):
                    log.warning("account_files_left", extra={"project": project["id"]})
        await db.rpc("close_account", {**close, "p_check": False})
    await db.auth(f"admin/users/{user['id']}", method="DELETE", admin=True)
    clear_session(response)
    return {"ok": True}


async def limited(profile: dict) -> bool:
    return not profile.get("is_public_demo") and (await state(profile["id"]))["plan"]["ai_usd"] is not None


async def refuse_older_engine(profile: dict):
    """The older chat engine does not count AI cost, so a workspace with a limit must not reach it."""
    if await limited(profile):
        raise HTTPException(403, "Open the project in the Design Studio to continue.")


# ---- administration --------------------------------------------------------
async def administrator(request: Request, response: Response, write=False):
    if write:
        same_origin(request)
    return await require_profile(request, response, admin=True)


@router.get("/admin/workspaces")
async def list_workspaces(request: Request, response: Response):
    await administrator(request, response)
    return {"workspaces": await db.rpc("workspace_list", {}), "plans": await db.rest("plans", params={"order": "sort.asc"}),
            "packs": await db.rest("ai_packs", params={"order": "price_usd.asc"})}


@router.post("/admin/workspaces/{workspace_id}")
async def change_workspace(workspace_id: str, data: Change, request: Request, response: Response):
    await administrator(request, response, write=True)
    values = data.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(400, "Nothing to change.")
    if "plan" in values:
        await db.one("plans", {"id": f"eq.{values['plan']}"})
    if not await db.update("workspaces", values, id=repo.identifier(workspace_id)):
        raise HTTPException(404, "Record not found.")
    return {"ok": True}


@router.post("/admin/plans/{plan_id}")
async def change_plan(plan_id: str, data: Plan, request: Request, response: Response):
    await administrator(request, response, write=True)
    if plan_id == "internal":
        raise HTTPException(400, "The unlimited plan cannot be changed.")
    if not await db.update("plans", data.model_dump(), id=plan_id):
        raise HTTPException(404, "Record not found.")
    return {"ok": True}


