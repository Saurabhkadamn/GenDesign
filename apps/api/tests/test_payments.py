"""Payments, closing an account, error alerts and daily backups."""
import base64
import gzip
import hashlib
import hmac
import json
import time

import pytest
from fastapi import HTTPException

from forma_api import accounts, alerts, backup, db, payments
from test_accounts import HERE, client, world  # noqa: F401

SHOP = "11111111-1111-4111-8111-111111111111"
SECRET = "whsec_" + base64.b64encode(b"k" * 24).decode()
PLAN = {"id": "trial", "renews": False, "ai_usd": 1}


class Answer:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.is_success = data, status, status < 400

    def json(self):
        return self.data


class Shop:
    """Polar and the database, as the payment code sees them."""

    def __init__(self, monkeypatch):
        self.subscriptions, self.orders, self.sent, self.saved = [], [], [], []
        self.workspace = {"id": SHOP, "role": "owner", "plan": PLAN, "payment": None}
        self.status = 200
        for name, value in {"POLAR_ACCESS_TOKEN": "t", "POLAR_WEBHOOK_SECRET": SECRET, "POLAR_SERVER": "sandbox"}.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(db, "client", lambda: self)
        monkeypatch.setattr(db, "rpc", self.rpc)
        monkeypatch.setattr(db, "rest", self.rest)
        monkeypatch.setattr(db, "one", self.one)
        monkeypatch.setattr(payments, "member", self.member)
        monkeypatch.setattr(payments, "owned", self.owned)

    async def request(self, method, url, *, params=None, json=None, headers=None):
        assert url.startswith("https://sandbox-api.polar.sh/v1/") and headers == {"Authorization": "Bearer t", "Polar-Version": "2026-10"}
        self.sent.append((url.split("/v1")[1], params, json))
        if self.status >= 400:
            return Answer({}, self.status)
        if method == "GET":
            rows = self.subscriptions if "subscriptions" in url else self.orders
            size = 2
            page = params["page"]
            return Answer({"items": rows[(page - 1) * size:page * size], "pagination": {"max_page": max(1, -(-len(rows) // size))}})
        return Answer({"url": "https://pay", "customer_portal_url": "https://portal"}, 201)

    async def rpc(self, name, data):
        self.saved.append((name, data))
        return True

    async def rest(self, table, *args, **kwargs):
        return {"ai_packs": [{"product_id": "extra", "ai_usd": 10}], "workspaces": [{"id": SHOP}]}[table]

    async def one(self, table, query, required=True):
        if table == "workspaces":
            return {"id": SHOP} if query["id"] == f"eq.{SHOP}" else None
        return {"id": "maker", "product_id": "prod"}

    async def member(self, *args, **kwargs):
        return {"id": "u", "email": "a@x.test"}

    async def owned(self, profile):
        return self.workspace


@pytest.fixture
def shop(monkeypatch):
    return Shop(monkeypatch)


def subscription(**values):
    return {"id": "s", "status": "active", "product_id": "prod", "cancel_at_period_end": False,
            "current_period_start": "2026-12-10T08:00:00Z", "current_period_end": "2027-01-10T08:00:00Z", **values}


def order(**values):
    return {"id": "o", "status": "paid", "paid": True, "product_id": "extra", "net_amount": 1500, "refunded_amount": 0, **values}


@pytest.mark.parametrize("change,payment", [({}, "active"), ({"cancel_at_period_end": True}, "ending"), ({"status": "past_due"}, "past_due")])
async def test_the_plan_follows_the_subscription(shop, change, payment):
    shop.subscriptions = [subscription(id="old", status="canceled"), subscription(id="x", status="canceled"), subscription(**change)]  # on page two
    await payments.sync(SHOP)
    assert shop.saved == [("set_subscription", {"p_workspace": SHOP, "p_product": "prod", "p_payment": payment, "p_start": "2026-12-10",
                                                "p_until": "2027-01-10T08:00:00Z"})]


async def test_bought_ai_use_counts_paid_orders_and_refunds(shop):
    shop.orders = [order(), order(id="half", refunded_amount=750), order(id="open", paid=False), order(id="plan", product_id="prod")]
    await payments.sync(SHOP)
    assert [(d["p_order"], d["p_usd"], d["p_refunded"]) for n, d in shop.saved if n == "add_ai_credit"] == [("o", 10, 0), ("half", 10, 0.5)]
    assert shop.saved[-1][0] == "set_subscription" and shop.saved[-1][1]["p_product"] is None


def signed(body: bytes, *, key=b"k" * 24, at=None):
    at = str(int(at or time.time()))
    mark = base64.b64encode(hmac.new(key, f"m1.{at}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"webhook-id": "m1", "webhook-timestamp": at, "webhook-signature": f"v1,wrong v1,{mark}"}


def test_only_genuine_and_fresh_messages_are_used(shop, client):  # noqa: F811
    body = json.dumps({"type": "order.paid", "data": {"customer": {"external_id": SHOP}}}).encode()
    send = lambda headers, content=body: client.post("/api/payments/webhook", content=content, headers=headers).status_code  # noqa: E731
    assert send({}) == send(signed(body, key=b"other")) == send(signed(body, at=time.time() - 400)) == send(signed(body), body + b" ") == 403
    assert send({**signed(body), "webhook-timestamp": "now"}) == 403
    assert not shop.sent
    assert send(signed(body)) == send(signed(body, key=SECRET.encode())) == 202  # both kinds of Polar secrets
    assert len(shop.sent) == 4
    for data in ({"type": "product.updated", "data": {}}, {"type": "order.paid", "data": {"customer": {"external_id": None}}},
                 {"type": "order.paid", "data": {"customer": {"external_id": "2" + SHOP[1:]}}}):
        other = json.dumps(data).encode()
        assert send(signed(other), other) == 202
    assert len(shop.sent) == 4
    shop.status = 500
    assert send(signed(body)) == 503  # so that Polar sends it again


def test_without_a_secret_every_message_is_refused(shop, client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POLAR_WEBHOOK_SECRET", "")
    body = b"{}"
    assert client.post("/api/payments/webhook", content=body, headers=signed(body, key=b"")).status_code == 403


def test_a_customer_pays_once_and_changes_the_plan_on_the_payment_page(shop, client):  # noqa: F811
    buy = lambda **data: client.post("/api/workspace/checkout", json=data, headers=HERE)  # noqa: E731
    assert buy(kind="pack", id="extra").status_code == 409  # not in the trial
    assert buy(kind="plan", id="maker").json() == {"url": "https://pay"}
    sent = shop.sent[-1][2]
    assert sent["external_customer_id"] == SHOP and sent["products"] == ["prod"] and sent["success_url"].startswith("http://localhost:3000/?settings=")
    shop.workspace |= {"payment": "active", "plan": {**PLAN, "id": "maker", "renews": True}}
    assert buy(kind="plan", id="team").json() == {"url": "https://portal"}  # never a second subscription
    assert buy(kind="pack", id="extra").json() == {"url": "https://pay"}
    shop.workspace["plan"]["id"] = "internal"
    assert buy(kind="plan", id="team").status_code == 409


async def test_a_wrong_server_name_never_receives_the_token(shop, monkeypatch):
    monkeypatch.setenv("POLAR_SERVER", "http://127.0.0.1:1/v1")
    with pytest.raises(HTTPException) as refused:
        await payments.polar("/orders/")
    assert refused.value.status_code == 503 and not shop.sent


# ---- closing an account ----------------------------------------------------
def leave(client, email="New@x.test"):  # noqa: F811
    return client.request("DELETE", "/api/account", json={"email": email}, headers=HERE)


def test_an_account_is_closed_only_by_its_owner_and_after_its_projects(world, client, monkeypatch):  # noqa: F811
    steps, refuse = [], None

    async def rpc(name, data):
        steps.append((name, data.get("p_check")))
        if refuse and name == "close_account":
            raise refuse
        return {"close_account": "owner", "projects_for": [{"id": "p1"}, {"id": "p2"}]}.get(name)

    async def delete_project(project, person):
        steps.append(("deleted", project))
        return project != "p2"  # a file that stays behind does not stop the rest
    monkeypatch.setattr(db, "rpc", rpc)
    monkeypatch.setattr(accounts.repo, "delete_project", delete_project)
    world.profile = {"id": "u", "active": True, "must_change_password": False, "role": "engineer", "email": "new@x.test", "display_name": "Ada"}
    client.cookies.set("forma_access", "a", path="/api")
    assert client.request("DELETE", "/api/account", json={"email": "new@x.test"}, headers={"Origin": "https://bad.example"}).status_code == 403
    assert leave(client, "someone@x.test").status_code == 400
    refuse = HTTPException(409, "Your plan is still active.")
    assert leave(client).status_code == 409
    assert steps == [("close_account", True)] and "admin/users/u" not in world.names()
    refuse, steps[:] = None, []
    assert leave(client).status_code == 200
    assert steps == [("close_account", True), ("projects_for", None), ("deleted", "p1"), ("deleted", "p2"), ("close_account", False)]
    assert world.names()[-1] == "admin/users/u"


# ---- alerts and backups ----------------------------------------------------
async def test_an_error_is_mailed_once_and_never_breaks_anything(monkeypatch):
    mails, first = [], True

    class Mail:
        async def post(self, url, *, headers, json):
            mails.append(json)
            return Answer({}, 500)

    async def rpc(name, data):
        if first is None:
            raise HTTPException(503)
        return first
    monkeypatch.setattr(db, "rpc", rpc)
    monkeypatch.setattr(db, "client", Mail)
    await alerts.report("/api/x", "ValueError")
    assert not mails  # no email service is set
    for name in ("RESEND_API_KEY", "FORMA_ALERT_EMAIL", "FORMA_EMAIL_FROM"):
        monkeypatch.setenv(name, "a@x.test")
    await alerts.report("/api/x", "ValueError")
    first = False
    await alerts.report("/api/x", "ValueError")
    first = None
    await alerts.report("/api/x", "ValueError")
    assert len(mails) == 1 and "ValueError" in mails[0]["text"]


async def test_a_backup_holds_every_row_but_no_passwords_and_old_ones_go(monkeypatch):
    rows, files, removed = [{"id": i} for i in range(1001)], {}, []

    async def rpc(name, data):
        return ["things"] if name == "backup_tables" else rows[data["p_from"]:data["p_from"] + data["p_most"]]

    async def auth(path, *, admin):
        return {"users": [{"id": "u", "email": "a@x.test", "encrypted_password": "never"}]}

    async def storage(path, method="GET", *, content=None, content_type=None, body=None):
        if path.startswith("object/list"):
            return [{"name": f"2026-01-0{i}.json.gz"} for i in range(1, 10)]
        if method == "DELETE":
            removed.extend(body["prefixes"])
        else:
            files[path] = content
    for name, value in {"rpc": rpc, "auth": auth, "storage": storage}.items():
        monkeypatch.setattr(db, name, value)
    assert (await backup.make())["rows"] == 1001
    data = json.loads(gzip.decompress(next(iter(files.values()))))
    assert data["tables"]["things"] == rows and "never" not in json.dumps(data)
    assert removed == ["backups/2026-01-02.json.gz", "backups/2026-01-01.json.gz"]


async def test_one_failed_daily_task_does_not_stop_the_others(monkeypatch, client):  # noqa: F811
    from forma_api import api
    told = []

    async def bad(*args):
        raise RuntimeError

    async def good(*args):
        return 3

    async def report(place, kind):
        told.append((place, kind))
    monkeypatch.setattr(api, "reconcile_research_dispatch", bad)
    monkeypatch.setattr(payments, "sync_all", good)
    monkeypatch.setattr(backup, "make", good)
    monkeypatch.setattr(alerts, "report", report)
    monkeypatch.setenv("CRON_SECRET", "s")
    assert client.get("/api/maintenance/daily").status_code == 401
    assert client.get("/api/maintenance/daily", headers={"Authorization": "Bearer s"}).json() == {"research": "failed", "payments": 3, "backup": 3}
    assert told == [("daily task: research", "RuntimeError")]
