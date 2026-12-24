"""Payments through Polar, which sells the plans, handles cards and tax, and sends the invoices.

A message from Polar is only a reason to ask Polar for the present state. So messages can come twice, late or in
the wrong order without harm. The workspace id is the customer's "external id" at Polar.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field

from . import alerts, db
from .accounts import home, member, owned, administrator
from .config import settings
from .contracts import Contract
from .repositories import projects as repo

router = APIRouter(prefix="/api")
log = logging.getLogger("forma.payments")
ADDRESS = {"production": "https://api.polar.sh/v1", "sandbox": "https://sandbox-api.polar.sh/v1"}
LIVE = ("active", "trialing", "past_due")


class Buy(Contract):
    kind: Literal["plan", "pack"]
    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")]


class Pack(Contract):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    price_usd: Annotated[float, Field(ge=0, le=100000)]
    ai_usd: Annotated[float, Field(gt=0, le=100000)]
    product_id: Annotated[str, Field(pattern=r"^[\w-]{1,100}$")] | None = None
    for_sale: bool


def ready() -> bool:
    return bool(os.getenv("POLAR_ACCESS_TOKEN"))


def address() -> str:
    where = os.getenv("POLAR_SERVER") or "production"
    if settings().environment == "local" and urlsplit(where).hostname == "127.0.0.1":
        return where  # the stand-in of the local check
    if where not in ADDRESS:
        raise HTTPException(503, "The payment service is not set up correctly.")
    return ADDRESS[where]


async def polar(path: str, method="GET", *, params=None, body=None) -> dict:
    if not ready():
        raise HTTPException(503, "Payments are not set up yet.")
    try:
        answer = await db.client().request(method, address() + path, params=params, json=body, headers={
            "Authorization": f"Bearer {os.environ['POLAR_ACCESS_TOKEN']}", "Polar-Version": "2026-10"})
    except httpx.HTTPError:
        raise HTTPException(503, "The payment service did not answer. Try again in a minute.") from None
    if not answer.is_success:
        log.error("polar_refused", extra={"path": path, "status": answer.status_code})
        raise HTTPException(404 if answer.status_code == 404 else 503, "The payment service could not do this. Try again in a minute.")
    return answer.json()


async def everything(path: str, workspace_id: str) -> list[dict]:
    found, page = [], 1
    while True:
        answer = await polar(path, params={"external_customer_id": workspace_id, "limit": 100, "page": page})
        found += answer["items"]
        if page >= answer["pagination"]["max_page"]:
            return found
        page += 1


async def sync(workspace_id: str):
    """Copy the present state of the customer: the running subscription, and bought AI use."""
    subscriptions = await everything("/subscriptions/", workspace_id)
    orders = await everything("/orders/", workspace_id)
    packs = {p["product_id"]: p for p in await db.rest("ai_packs", params={"product_id": "not.is.null"})}
    for order in orders:
        pack = packs.get(order["product_id"])
        if pack and order["paid"]:
            back = order["refunded_amount"] / order["net_amount"] if order["net_amount"] else float(order["status"] == "refunded")
            await db.rpc("add_ai_credit", {"p_workspace": workspace_id, "p_order": order["id"], "p_usd": pack["ai_usd"],
                                           "p_refunded": round(min(max(back, 0), 1), 6)})
    live = [s for s in subscriptions if s["status"] in LIVE]
    if not live:
        await db.rpc("set_subscription", {"p_workspace": workspace_id, "p_product": None, "p_payment": None, "p_start": None, "p_until": None})
        return
    # Polar allows one subscription per customer. If there were two, a paid one counts, and then the newest.
    now = max(live, key=lambda s: (s["status"] != "past_due", s["current_period_start"]))
    payment = "past_due" if now["status"] == "past_due" else "ending" if now["cancel_at_period_end"] else "active"
    await db.rpc("set_subscription", {"p_workspace": workspace_id, "p_product": now["product_id"], "p_payment": payment,
                                      "p_start": now["current_period_start"][:10], "p_until": now["current_period_end"]})


async def sync_all() -> int:
    """Once a day, in case a message was lost."""
    if not ready():
        return 0
    rows = await db.rest("workspaces", params={"payment": "not.is.null", "select": "id"})
    for row in rows:
        try:
            await sync(row["id"])
        except HTTPException:
            await alerts.report("payments", "daily check failed")
    return len(rows)


def genuine(body: bytes, headers, secret: str, now: float | None = None) -> bool:
    """Standard Webhooks signature. Older Polar secrets sign with the whole text of the secret."""
    sent = headers.get("webhook-timestamp", "")
    if not secret or not sent.isdigit() or abs((now or time.time()) - int(sent)) > 300:
        return False
    keys = [secret.encode()]
    try:
        keys.append(base64.b64decode(secret.removeprefix("whsec_"), validate=True))
    except ValueError:
        pass
    signed = f"{headers.get('webhook-id', '')}.{sent}.".encode() + body
    right = [base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode() for key in keys]
    given = [part[3:] for part in headers.get("webhook-signature", "").split() if part.startswith("v1,")]
    return any(hmac.compare_digest(a.encode(), b.encode()) for a in right for b in given)


@router.post("/payments/webhook", status_code=202)
async def webhook(request: Request):
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 1_000_000:
            raise HTTPException(413, "Too large.")
    if not genuine(body, request.headers, os.getenv("POLAR_WEBHOOK_SECRET", "")):
        raise HTTPException(403, "Wrong signature.")
    try:
        event = json.loads(body)
        kind, data = event["type"], event["data"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Invalid message.") from None
    if not kind.startswith(("subscription.", "order.", "customer.state_changed")):
        return {"ok": True}
    customer = data if kind.startswith("customer.") else data.get("customer") or {}
    try:
        workspace_id = repo.identifier(customer.get("external_id") or "")
    except HTTPException:
        return {"ok": True}  # a sale outside the app
    if await db.one("workspaces", {"id": f"eq.{workspace_id}"}, required=False):
        try:
            await sync(workspace_id)
        except HTTPException:
            await alerts.report("payments", "a payment message could not be used")
            raise  # Polar sends it again
    return {"ok": True}


@router.post("/workspace/checkout")
async def checkout(data: Buy, request: Request, response: Response):
    """The address of Polar's payment page. A plan change of a paying customer is done on Polar's own page."""
    profile = await member(request, response, write=True)
    workspace = await owned(profile)
    item = await db.one("plans" if data.kind == "plan" else "ai_packs", {"id": f"eq.{data.id}", "for_sale": "is.true"})
    if not item["product_id"]:
        raise HTTPException(409, "This is not on sale yet.")
    if workspace["plan"]["id"] == "internal":
        raise HTTPException(409, "This workspace has no limits, so there is nothing to buy.")
    if data.kind == "pack" and not workspace["plan"]["renews"]:
        raise HTTPException(409, "Extra AI use can be bought with a paid plan.")
    if data.kind == "plan" and workspace["payment"]:
        return {"url": await portal(workspace["id"], request)}
    made = await polar("/checkouts/", "POST", body={
        "products": [item["product_id"]], "external_customer_id": workspace["id"], "customer_email": profile["email"],
        "success_url": home(request) + "/?settings=plan&paid=" + data.kind})
    return {"url": made["url"]}


async def portal(workspace_id: str, request: Request) -> str:
    made = await polar("/customer-sessions/", "POST", body={"external_customer_id": workspace_id, "return_url": home(request) + "/?settings=plan"})
    return made["customer_portal_url"]


@router.post("/workspace/payment")
async def manage(request: Request, response: Response):
    """Polar's page for the card, the invoices, changing the plan and cancelling."""
    workspace = await owned(await member(request, response, write=True))
    return {"url": await portal(workspace["id"], request)}


@router.post("/workspace/payment/refresh")
async def refresh(request: Request, response: Response):
    """After paying, the customer may be back before the message from Polar."""
    workspace = await owned(await member(request, response, write=True))
    if ready():
        await sync(workspace["id"])
    return {"ok": True}


@router.post("/admin/packs/{pack_id}")
async def change_pack(pack_id: str, data: Pack, request: Request, response: Response):
    await administrator(request, response, write=True)
    if not await db.update("ai_packs", data.model_dump(), id=pack_id):
        raise HTTPException(404, "Record not found.")
    return {"ok": True}
