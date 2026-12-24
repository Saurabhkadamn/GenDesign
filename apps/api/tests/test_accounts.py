"""Sign-up, workspaces and the price of AI calls."""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from forma_api import accounts, api, db, models, security
from forma_api.main import app
from forma_api.studio import agent, service, spend
from test_studio import PRICE, Studio

HERE = {"Origin": "http://localhost:3000"}
SESSION = {"access_token": "a", "refresh_token": "r", "user": {"id": "u", "email": "new@x.test", "email_confirmed_at": "2026-01-01"}}
NEW = {"email": "new@x.test", "password": "a long password"}


class World:
    """The sign-in service and the database, as the API sees them."""

    def __init__(self, monkeypatch):
        self.calls, self.open, self.answers, self.invite, self.plan = [], True, {}, None, {"ai_usd": 1, "storage_mb": 50}
        self.user, self.profile = SESSION["user"], None
        monkeypatch.setattr(db, "auth", self.auth)
        monkeypatch.setattr(db, "one", self.one)
        monkeypatch.setattr(db, "rpc", self.rpc)
        monkeypatch.setattr(db, "update", self.update)
        ready = type("S", (), {**{k: getattr(security.settings(), k) for k in security.settings().__dataclass_fields__}, "configured": True})()
        for module in (accounts, api, security):
            monkeypatch.setattr(module, "settings", lambda: ready)

    async def auth(self, path, *, method="GET", token=None, body=None, admin=False):
        self.calls.append((path, body))
        if path == "user" and method == "GET":
            return self.user
        answer = self.answers.get(path, SESSION)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def one(self, table, query, required=True):
        return {"app_settings": {"settings": {"signupsOpen": self.open}}, "workspace_invites": self.invite, "profiles": self.profile,
                "workspaces": {"name": "Pumps Ltd"}}[table]

    async def rpc(self, name, data):
        self.calls.append((name, data))
        return {"id": "w", "role": "member", "plan": self.plan, "used": {"storageMb": 49.5}} if name == "workspace_state" else "w"

    async def update(self, table, values, **where):
        self.calls.append((table, values))
        return [values]

    def names(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_sign_up_waits_for_the_email_code_and_then_makes_a_workspace(world, client):
    world.answers["signup"] = {"id": "u"}
    assert client.post("/api/auth/signup", json=NEW, headers=HERE).json() == {"next": "code"}
    assert not client.cookies
    assert client.post("/api/auth/verify", json={"email": NEW["email"], "code": " 123456 "}, headers=HERE).json() == {"next": "setup"}
    assert world.calls[-1] == ("verify", {"type": "email", "email": NEW["email"], "token": "123456"})
    assert client.get("/api/session").json()["setup"] == {"email": "new@x.test"}
    assert client.post("/api/auth/workspace", json={"name": "Ada", "company": "Pumps"}, headers=HERE).status_code == 201
    assert world.calls[-1] == ("create_workspace", {"p_user": "u", "p_email": "new@x.test", "p_name": "Ada", "p_company": "Pumps", "p_plan": "trial"})


def test_closed_sign_up_lets_only_invited_people_in(world, client):
    world.open = False
    assert client.get("/api/auth/options").json() == {"signups": False, "google": False, "public": False, "plans": []}
    assert client.post("/api/auth/signup", json=NEW, headers=HERE).status_code == 403
    client.cookies.set("forma_access", "a")
    assert client.post("/api/auth/workspace", json={"name": "Ada"}, headers=HERE).status_code == 403
    assert "create_workspace" not in world.names()
    token = "t" * 32
    assert client.post("/api/auth/signup", json={**NEW, "invite": token}, headers=HERE).status_code == 403  # unknown or old link
    world.invite = {"email": "someone@x.test", "workspace_id": "w"}
    assert client.post("/api/auth/signup", json={**NEW, "invite": token}, headers=HERE).status_code == 403  # another person's link
    world.invite["email"] = NEW["email"]
    assert client.post("/api/auth/signup", json={**NEW, "invite": token}, headers=HERE).status_code == 200
    assert client.post("/api/auth/workspace", json={"name": "Ada", "invite": token}, headers=HERE).status_code == 201
    assert world.calls[-1][0] == "join_workspace" and world.calls[-1][1]["p_token_hash"] == accounts.digest(token) != token


def test_an_unconfirmed_address_gets_no_workspace(world, client):
    world.user = {"id": "u", "email": "new@x.test"}
    client.cookies.set("forma_access", "a")
    assert client.post("/api/auth/workspace", json={"name": "Ada"}, headers=HERE).status_code == 403
    assert client.get("/api/session").status_code == 403
    world.answers["token?grant_type=password"] = {**SESSION, "user": world.user}
    assert client.post("/api/auth/login", json=NEW, headers=HERE).status_code == 403


def test_a_disabled_person_cannot_start_again_as_a_new_one(world, client):
    world.profile = {"id": "u", "active": False}
    client.cookies.set("forma_access", "a")
    assert client.get("/api/session").status_code == 403
    assert client.post("/api/auth/login", json=NEW, headers=HERE).status_code == 403


def test_other_websites_and_bad_input_are_refused(world, client):
    for path, data in (("signup", NEW), ("verify", {"email": "a@b.c", "code": "123456"}), ("recover", {"email": "a@b.c"}),
                       ("reset", {**NEW, "code": "123456"}), ("resend", {"email": "a@b.c"}), ("workspace", {"name": "Ada"})):
        assert client.post(f"/api/auth/{path}", json=data, headers={"Origin": "https://bad.example"}).status_code == 403, path
    for data in ({**NEW, "password": "short"}, {**NEW, "email": "nobody"}, {**NEW, "plan": "internal"}):
        assert client.post("/api/auth/signup", json=data, headers=HERE).status_code == 400
    assert not world.calls


def test_the_sign_in_service_does_not_leak_its_reasons(world, client):
    world.answers |= {"verify": HTTPException(401, "secret detail"), "recover": HTTPException(401, "secret detail")}
    for path, data in (("verify", {"email": "a@b.c", "code": "123456"}), ("recover", {"email": "a@b.c"})):
        answer = client.post(f"/api/auth/{path}", json=data, headers=HERE)
        assert answer.status_code == 400 and "secret" not in answer.text


def test_a_forgotten_password_is_changed_only_with_the_code(world, client):
    assert client.post("/api/auth/reset", json={**NEW, "code": "123456"}, headers=HERE).status_code == 200
    assert world.names() == ["verify", "user", "profiles"]
    world.calls.clear()
    world.answers["verify"] = HTTPException(401)
    assert client.post("/api/auth/reset", json={**NEW, "code": "000000"}, headers=HERE).status_code == 400
    assert world.names() == ["verify"]


def test_google_sign_in_can_be_finished_only_by_the_browser_that_started_it(world, client, monkeypatch):
    assert client.get("/api/auth/google", follow_redirects=False).status_code == 404
    monkeypatch.setenv("FORMA_GOOGLE_SIGN_IN", "true")
    stranger = client.get("/api/auth/callback?code=x", follow_redirects=False)
    assert stranger.headers["location"].endswith("/?signin=failed") and not world.calls
    away = client.get("/api/auth/google", headers={"Host": "bad.example"}, follow_redirects=False)
    assert "redirect_to=http%3A%2F%2Flocalhost%3A3000" in away.headers["location"] and "bad.example" not in away.headers["location"]
    back = client.get("/api/auth/callback?code=x", follow_redirects=False)
    assert back.headers["location"] == "http://localhost:3000/" and world.calls[-1][1]["code_verifier"]
    assert any(c.startswith("member=1;") and "Path=/;" in c for c in back.headers.get_list("set-cookie"))  # the app opens, not the website


def test_only_the_owner_and_the_administrator_change_things(world, client):
    world.profile = {"id": "u", "active": True, "must_change_password": False, "role": "engineer", "email": "new@x.test", "display_name": "Ada"}
    client.cookies.set("forma_access", "a")
    assert client.post("/api/workspace", json={"name": "Mine"}, headers=HERE).status_code == 403
    assert client.get("/api/admin/workspaces").status_code == 403
    assert client.post(f"/api/admin/workspaces/{'0' * 8}-0000-4000-8000-000000000000", json={"plan": "internal"}, headers=HERE).status_code == 403
    assert client.post("/api/admin/plans/trial", json={}, headers=HERE).status_code in (400, 403)
    world.profile["is_public_demo"] = True
    assert client.post("/api/workspace/invites", json={"email": "a@b.c"}, headers=HERE).status_code == 403
    assert not {"workspaces", "plans", "invite_member"} & set(world.names())


async def test_the_older_engine_is_closed_for_workspaces_with_a_limit(world):
    with pytest.raises(HTTPException) as refused:
        await accounts.refuse_older_engine({"id": "u"})
    assert refused.value.status_code == 403
    world.plan = {"ai_usd": None}
    await accounts.refuse_older_engine({"id": "u"})


# ---- the price of AI calls -------------------------------------------------
def test_cost_is_counted_from_tokens_when_the_provider_gives_none():
    tokens = {"inputTokens": 1_000_000, "cachedTokens": 600_000, "outputTokens": 100_000}
    assert spend.actual(tokens, PRICE) == pytest.approx(0.4 + 0.06 + 1.0)
    assert spend.actual({**tokens, "cost": 0.5}, PRICE) == 0.5


async def test_an_unknown_price_uses_the_high_safe_one(monkeypatch):
    async def one(*args, **kwargs):
        return {"settings": {}}

    async def catalog(*args):
        return [{"id": "router", "pricing": {"prompt": "-1", "completion": "-1"}}, {"id": "known", "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]
    monkeypatch.setattr(db, "one", one)
    monkeypatch.setattr(models, "catalog", catalog)
    assert await spend.price({"model_id": "x", "provider": "anthropic"}) == spend.SAFE
    assert await spend.price({"model_id": "router"}) == spend.SAFE
    assert await spend.price({"model_id": "known"}) == pytest.approx({"input": 1, "cached": 1, "output": 2})


class Paid(Studio):
    room, held = 16000, None

    async def rpc(self, name, data):
        if name in ("reserve_ai", "settle_ai"):
            self.money = [*getattr(self, "money", []), (name, data)]
            if name == "reserve_ai" and self.room is None:
                raise HTTPException(402, "Your plan's AI use is finished.")
            return {"id": 7, "tokens": self.room}
        return await super().rpc(name, data)


async def run(studio):
    while await service.advance("j", "w") == "next":
        pass
    return studio.finished


async def test_a_finished_plan_stops_the_chat_before_the_model_is_asked(monkeypatch):
    studio = Paid(monkeypatch, [[("finish", {"message": "never"})]], [])
    studio.room = None
    done = await run(studio)
    assert done["p_status"] == "failed" and "AI use is finished" in done["p_reply"] and len(studio.turns) == 1


async def test_the_answer_is_no_longer_than_the_plan_can_pay_for(monkeypatch):
    studio, asked = Paid(monkeypatch, [], []), []
    studio.room = 1700

    async def turn(config, messages, tools, max_tokens):
        asked.append(max_tokens)
        return {"calls": [{"id": "c", "name": "finish", "input": {"message": "Done."}}], "message": {"role": "assistant", "content": None},
                "inputTokens": 1000, "outputTokens": 100}
    monkeypatch.setattr(models, "turn", turn)
    await run(studio)
    assert asked == [1700] and [n for n, _ in studio.money] == ["reserve_ai", "settle_ai"]
    held = studio.money[0][1]
    assert held["p_input_usd"] * 1e6 > len(json.dumps(agent.TOOLS)) / 4 and held["p_token_usd"] == PRICE["output"] / 1e6
    assert studio.money[1][1]["p_usd"] == pytest.approx(0.002)


@pytest.mark.parametrize("category,returned", [("overloaded", True), ("timeout", False)])
async def test_the_reserved_cost_comes_back_only_when_nothing_was_charged(monkeypatch, category, returned):
    studio = Paid(monkeypatch, [], [])

    async def down(*args, **kwargs):
        raise models.ModelFailure(category, "The model did not answer.")
    monkeypatch.setattr(models, "turn", down)
    await service.advance("j", "w")
    assert ("settle_ai" in [n for n, _ in studio.money]) == returned


def test_visitors_see_the_website_only_on_the_hosted_version(monkeypatch):
    for setting, vercel, shown in ((None, None, False), (None, "1", True), ("", "1", True), ("false", "1", False), ("true", None, True)):
        for name, value in (("FORMA_PUBLIC_SITE", setting), ("VERCEL", vercel)):
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        assert accounts.public_site() is shown
