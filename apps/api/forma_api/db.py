"""Small asynchronous Supabase REST adapter with no raw errors in public responses."""
import asyncio
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from .config import settings

_client: httpx.AsyncClient | None = None
_STORAGE_UPLOAD_RETRY_DELAYS = (0.25, 0.75)
_STORAGE_UPLOAD_RETRYABLE_STATUSES = frozenset({
    408, 425, 500, 502, 503, 504, 520, 521, 522, 523, 524, 525, 526,
})


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=20, follow_redirects=False)
    return _client


async def close_client():
    if _client is not None:
        await _client.aclose()


def headers(token: str | None = None) -> dict[str, str]:
    cfg = settings()
    # Supabase secret keys use apikey; user JWTs additionally use Authorization.
    return key_headers(cfg.supabase_key, token)


def key_headers(key: str, token: str | None = None) -> dict[str, str]:
    """Self-hosted Supabase has JWT keys, and its services read the role from Authorization."""
    bearer = token or (key if key.startswith("eyJ") else None)
    return {"apikey": key, **({"Authorization": f"Bearer {bearer}"} if bearer else {})}


async def rest(table: str, method="GET", *, params=None, body=None, prefer=None) -> Any:
    cfg = settings()
    if not cfg.configured:
        raise HTTPException(503, "Connect Supabase to enable your workspace.")
    response = await client().request(method, f"{cfg.supabase_url}/rest/v1/{table}", params=params, json=body,
                                      headers={**headers(), "Prefer": prefer or "return=representation"})
    if not response.is_success:
        # Never include provider payloads: they may contain private source or credentials.
        code = response.json().get("message", "") if response.headers.get("content-type", "").startswith("application/json") else ""
        known = {
            "STALE_REVISION": (409, "The project changed. Refresh before sending your request."),
            "IDEMPOTENCY_CONFLICT": (409, "This request key belongs to different work. Refresh and submit the drawing again."),
            "INVALID_DRAWING_REQUEST": (422, "The drawing request is incomplete or exceeds its limits."),
            "RUN_NOT_PAUSED": (409, "Only paused work can be continued."),
            "RUN_NOT_ACTIVE": (409, "This run is no longer active. Resume it before publishing."),
            "LEASE_LOST": (409, "The worker lease expired. Continue to retry this run."),
            "VALIDATION_REQUIRED": (422, "The CAD validation evidence is incomplete."),
            "ACCOUNT_INACTIVE": (403, "The account is not active for publishing."),
            "PUBLIC_DEMO_DAILY_LIMIT": (429, "The shared demo has used its six design runs for the last 24 hours. Please try again later."),
            "PROJECT_BUSY": (409, "This project is still working. Stop the current step, then delete it."),
            "STUDIO_BUSY": (409, "This design is busy. Wait for the current step, or stop it."),
            "AI_LIMIT": (402, "Your plan's AI use is finished. Editing by hand still works. Open Settings to see your plan."),
            "TRIAL_POOL_EMPTY": (402, "The free trials have used all their AI for this month. Editing by hand still works. Open Settings to see the plans."),
            "PAYMENT_DUE": (402, "The last payment failed, so the AI is stopped. Open Settings to update the card. Editing by hand still works."),
            "WORKSPACE_HAS_PEOPLE": (409, "Other people still use this workspace. Remove them first, then close your account."),
            "PLAN_ACTIVE": (409, "Your plan is still active. Cancel it first, then close your account."),
            "ACCOUNT_PROTECTED": (403, "This account cannot be closed here."),
            "CAD_LIMIT": (402, "Your plan's CAD work is finished. Open Settings to see your plan."),
            "PROJECT_LIMIT": (402, "Your plan has no room for another project. Delete one, or open Settings to see the plans."),
            "MEMBER_LIMIT": (402, "This plan has no room for another person."),
            "WORKSPACE_PAUSED": (403, "This workspace is paused. Contact support."),
            "ACCOUNT_EXISTS": (409, "This account already has a workspace. Sign in again."),
            "ALREADY_IN_WORKSPACE": (409, "You already have a workspace with projects or people in it. Ask for the invitation with another email address."),
            "INVITE_INVALID": (403, "This invitation has expired, was used, or belongs to another email address."),
            "OWNER_ONLY": (403, "Only the owner of the workspace can do this."),
            "NOT_FOUND": (404, "Record not found."),
            "EMERGENCY_STOP": (503, "CAD publication is temporarily stopped by the administrator."),
        }
        for key, (status_code, message) in known.items():
            if key in code:
                raise HTTPException(status_code, message)
        raise HTTPException(503, "The project database could not complete this operation.")
    return response.json() if response.content else None


async def one(table: str, params: dict, *, required=True) -> dict | None:
    rows = await rest(table, params={**params, "limit": "1"})
    if not rows:
        if required:
            raise HTTPException(404, "Record not found.")
        return None
    return rows[0]


async def rpc(name: str, body: dict):
    return await rest(f"rpc/{name}", "POST", body=body)


async def update(table: str, body: dict, **filters):
    return await rest(table, "PATCH", params={k: f"eq.{v}" for k, v in filters.items()}, body=body)


async def insert(table: str, body: dict, *, conflict: str | None = None):
    return await rest(table, "POST", params={"on_conflict": conflict} if conflict else None, body=body,
                      prefer="resolution=merge-duplicates,return=representation" if conflict else None)


async def auth(path: str, *, method="GET", token=None, body=None, admin=False):
    cfg = settings()
    key = cfg.supabase_key if admin else cfg.publishable_key
    response = await client().request(method, f"{cfg.supabase_url}/auth/v1/{path}", json=body,
                                      headers=key_headers(key, token))
    if not response.is_success:
        raise HTTPException(401 if not admin else 400, "Authentication could not be completed. Check your account details.")
    return response.json() if response.content else {}


async def storage(path: str, method="GET", *, content=None, content_type=None, body=None):
    cfg = settings()
    url = f"{cfg.supabase_url}/storage/v1/{path}"
    request_headers = {**headers(), "x-upsert": "true",
                       **({"Content-Type": content_type} if content_type else {})}
    # CAD artifact uploads use a stable candidate path and x-upsert, so retrying
    # the identical bytes is idempotent even if the first response was lost.
    retry_upload = (
        method.upper() == "POST" and content is not None
        and path.startswith("object/cad-private/")
    )
    attempts = 1 + len(_STORAGE_UPLOAD_RETRY_DELAYS) if retry_upload else 1

    for attempt in range(attempts):
        try:
            response = await client().request(method, url, json=body, content=content,
                                              headers=request_headers)
        except httpx.TransportError:
            if not retry_upload:
                raise
            if attempt < attempts - 1:
                await asyncio.sleep(_STORAGE_UPLOAD_RETRY_DELAYS[attempt])
                continue
            raise HTTPException(
                503, f"Private file storage upload failed after {attempts} attempts (network error)."
            ) from None

        if response.is_success:
            return response.json() if response.content else {}

        retryable = retry_upload and response.status_code in _STORAGE_UPLOAD_RETRYABLE_STATUSES
        if retryable and attempt < attempts - 1:
            await asyncio.sleep(_STORAGE_UPLOAD_RETRY_DELAYS[attempt])
            continue

        if retryable:
            message = (f"Private file storage upload failed after {attempts} attempts "
                       f"(upstream HTTP {response.status_code}).")
        elif retry_upload and 400 <= response.status_code < 500:
            message = f"Private file storage rejected the upload (upstream HTTP {response.status_code})."
        else:
            message = "Private file storage is temporarily unavailable."
        raise HTTPException(503, message)

    raise HTTPException(503, "Private file storage upload failed after bounded retries.")


def object_path(path: str) -> str:
    return quote(path, safe="/")


async def remove_folder(prefix: str):
    """Delete every private file below a folder. Storage lists one level at a time."""
    folders, files = [prefix.strip("/")], []
    while folders:
        folder, offset = folders.pop(), 0
        while True:
            rows = await storage("object/list/cad-private", "POST", body={"prefix": folder, "limit": 1000, "offset": offset})
            for row in rows:
                (files if row.get("id") else folders).append(f"{folder}/{row['name']}")
            if len(rows) < 1000:
                break
            offset += 1000
    for start in range(0, len(files), 1000):
        await storage("object/cad-private", "DELETE", body={"prefixes": files[start:start + 1000]})


async def storage_bytes(path: str, maximum: int = 40 * 1024 * 1024) -> bytes:
    """Bound binary reads from an already authorized artifact's database path."""
    cfg = settings()
    async with client().stream("GET", f"{cfg.supabase_url}/storage/v1/object/cad-private/{object_path(path)}",
                               headers=headers()) as response:
        if not response.is_success:
            raise HTTPException(503, "The accepted CAD file could not be read.")
        chunks, total = [], 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > maximum:
                raise HTTPException(413, "The accepted CAD file exceeds its size limit.")
            chunks.append(chunk)
    if not total:
        raise HTTPException(503, "The accepted CAD file is empty.")
    return b"".join(chunks)
