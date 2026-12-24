import base64
from dataclasses import replace
import json

from cryptography.exceptions import InvalidTag
from fastapi import HTTPException, Request, Response
import pytest

from forma_api import security, tracing
from forma_api.config import settings


def test_role_bound_encryption_and_http_only_cookies(monkeypatch):
    monkeypatch.setattr(security, "settings", lambda: replace(settings(), encryption_key=base64.b64encode(bytes(range(32))).decode(), secure_cookies=True))
    encrypted = security.encrypt_secret("private-model-key", "coordinator")
    assert security.decrypt_secret(encrypted, "coordinator") == "private-model-key"
    with pytest.raises(InvalidTag):
        security.decrypt_secret(encrypted, "cad")
    response = Response()
    security.set_session(response, {"access_token": "access", "refresh_token": "refresh"})
    *session, member = response.headers.getlist("set-cookie")
    assert len(session) == 2 and all("HttpOnly" in cookie and "Secure" in cookie and "Path=/api" in cookie for cookie in session)
    assert member.startswith("member=1;") and "Secure" in member  # readable by the page, and holds nothing about the person


@pytest.mark.parametrize("origin", [None, "https://attacker.example", "http://localhost:3000.evil.example"])
def test_mutations_reject_missing_or_wrong_origin(origin):
    headers = [(b"origin", origin.encode())] if origin else []
    with pytest.raises(HTTPException) as error:
        security.same_origin(Request({"type": "http", "headers": headers}))
    assert error.value.status_code == 403


def test_trace_credentials_and_signed_urls_are_removed():
    data = {"inputs": {"headers": {"Authorization": "Bearer topsecret", "Cookie": "session=secret"}, "apiKey": "private"},
            "source": "print('sk-or-v1-private0123456789')", "result": "Download https://example.com/file?token=download-secret", "other": "known-secret"}
    safe = json.dumps(tracing.sanitize(data, ["known-secret"]))
    for secret in ["topsecret", "session=secret", "private0123456789", "download-secret", "known-secret"]:
        assert secret not in safe


def test_remote_tracing_requires_tls(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "testing-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://remote.example")
    with pytest.raises(ValueError, match="HTTPS"):
        tracing.config()
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com")
    endpoint, key, project = tracing.config()
    assert endpoint == "https://api.smith.langchain.com"
    assert key == "testing-key"


def test_custom_paid_model_can_keep_saved_key_without_exposing_it(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api
    from forma_api.main import app
    saved = []
    async def profile(*args, **kwargs): return {"id": "admin", "role": "admin"}
    async def one(*args, **kwargs): return {"encrypted_key": "existing-encrypted-key", "key_hint": "masked", "version": 7}
    async def stage(name, payload):
        assert name=='stage_model_candidate'
        saved.append(payload['p_config'])
        return payload['p_expected_version']+1
    monkeypatch.setattr(api, "require_profile", profile)
    monkeypatch.setattr(api.db, "one", one)
    monkeypatch.setattr(api.db, "rpc", stage)
    with TestClient(app) as client:
        response = client.post("/api/admin/models", headers={"Origin": "http://localhost:3000"},
            json={"role": "cad", "modelId": "provider/arbitrary-paid-model", "apiKey": ""})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert saved[0]["model_id"] == "provider/arbitrary-paid-model"
    assert saved[0]["encrypted_key"] == "existing-encrypted-key"
    assert 'active' not in saved[0] and 'tested_at' not in saved[0]


def test_public_demo_cannot_change_shared_password(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api
    from forma_api.main import app

    async def demo_profile(*args, **kwargs):
        return {"id": "demo", "role": "engineer", "is_public_demo": True}

    monkeypatch.setattr(api, "require_profile", demo_profile)
    with TestClient(app) as client:
        response = client.post("/api/auth/password",
            headers={"Origin": "http://localhost:3000"},
            json={"password": "new-public-password"})
    assert response.status_code == 403
    assert "shared demo" in response.json()["error"]


def test_public_demo_follow_up_limit_is_checked_before_dispatch(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api
    from forma_api.main import app

    async def demo_profile(*args, **kwargs):
        return {"id": "demo", "role": "engineer", "is_public_demo": True}
    async def owned_run(*args, **kwargs):
        return {"id": "run", "backend_version": 3,
            "execution_environment": settings().environment, "status": "paused"}
    async def messages(*args, **kwargs):
        return [{"id": str(i)} for i in range(4)]

    monkeypatch.setattr(api, "require_profile", demo_profile)
    monkeypatch.setattr(api.repo, "owned_run", owned_run)
    monkeypatch.setattr(api.db, "rest", messages)
    with TestClient(app) as client:
        response = client.post("/api/runs/run/continue",
            headers={"Origin": "http://localhost:3000"})
    assert response.status_code == 429
    assert "follow-up limit" in response.json()["error"]


def test_continue_does_not_change_operations_for_an_active_run(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api, engine
    from forma_api.main import app

    async def profile(*args, **kwargs):
        return {"id": "owner", "role": "engineer", "is_public_demo": False}

    async def owned_run(*args, **kwargs):
        return {
            "id": "run",
            "backend_version": 3,
            "execution_environment": settings().environment,
            "status": "running",
            "harness_version": 4,
        }

    async def unexpected_retry(*args, **kwargs):
        raise AssertionError("An active run's operation receipts must not be changed")

    async def allowed(profile):
        pass

    monkeypatch.setattr(api, "refuse_older_engine", allowed)
    monkeypatch.setattr(api, "require_profile", profile)
    monkeypatch.setattr(api.repo, "owned_run", owned_run)
    monkeypatch.setattr(engine, "authorize_ambiguous_retry", unexpected_retry)
    with TestClient(app) as client:
        response = client.post(
            "/api/runs/run/continue", headers={"Origin": "http://localhost:3000"}
        )
    assert response.status_code == 409
    assert "not waiting" in response.json()["error"]


def test_v4_continue_uses_atomic_resume_authorization(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api, engine
    from forma_api.graphs import runner
    from forma_api.main import app
    from forma_api.services import runs

    calls = []

    async def profile(*args, **kwargs):
        return {"id": "owner", "role": "engineer", "is_public_demo": False}

    async def owned_run(*args, **kwargs):
        return {
            "id": "run",
            "backend_version": 3,
            "execution_environment": settings().environment,
            "status": "paused",
            "harness_version": 4,
        }

    async def resume(run_id, owner_id, value):
        calls.append(("resume", run_id, owner_id, value))

    async def dispatch(run_id, value):
        calls.append(("dispatch", run_id, value))

    async def unexpected(*args, **kwargs):
        raise AssertionError("V4 retry authorization belongs to the resume transaction")

    async def allowed(profile):
        pass

    monkeypatch.setattr(api, "refuse_older_engine", allowed)
    monkeypatch.setattr(api, "require_profile", profile)
    monkeypatch.setattr(api.repo, "owned_run", owned_run)
    monkeypatch.setattr(runs, "resume", resume)
    monkeypatch.setattr(runner, "dispatch_run", dispatch)
    monkeypatch.setattr(engine, "authorize_ambiguous_retry", unexpected)
    monkeypatch.setattr(api.db, "insert", unexpected)
    with TestClient(app) as client:
        response = client.post(
            "/api/runs/run/resume",
            headers={"Origin": "http://localhost:3000"},
            json={"kind": "continue", "message": "Preserve every clearance"},
        )
    assert response.status_code == 200
    assert calls == [
        ("resume", "run", "owner", {"kind": "continue", "message": "Preserve every clearance"}),
        ("dispatch", "run", {"kind": "continue", "message": "Preserve every clearance"}),
    ]


def test_admin_can_save_encrypted_ordered_gemini_keys(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api
    from forma_api.main import app

    monkeypatch.setattr(security, "settings", lambda: replace(
        settings(), encryption_key=base64.b64encode(bytes(range(32))).decode()))
    saved = []

    async def profile(*args, **kwargs):
        return {"id": "admin", "role": "admin"}

    async def one(*args, **kwargs):
        return None

    async def stage(name, payload):
        assert name=='stage_model_candidate'
        saved.append(payload['p_config'])
        return payload['p_expected_version']+1

    monkeypatch.setattr(api, "require_profile", profile)
    monkeypatch.setattr(api.db, "one", one)
    monkeypatch.setattr(api.db, "rpc", stage)
    keys = ["AQ.primary-private-key", "AQ.backup-two-private-key", "AQ.backup-three-private-key"]
    with TestClient(app) as client:
        response = client.post("/api/admin/models", headers={"Origin": "http://localhost:3000"}, json={
            "role": "coordinator", "provider": "openai_compatible",
            "baseUrl": "https://generativelanguage.googleapis.com/v1beta/openai",
            "modelId": "gemini-3.7-flash", "apiKeys": keys,
            "contextLength": 65536,
        })

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert security.decrypt_secret_set(saved[0]["encrypted_key"], "coordinator") == keys
    assert all(key not in saved[0]["encrypted_key"] for key in keys)
    assert saved[0]["key_hint"].endswith(keys[0][-4:])


def test_admin_rejects_multiple_keys_for_non_gemini_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from forma_api import api
    from forma_api.main import app

    async def profile(*args, **kwargs):
        return {"id": "admin", "role": "admin"}

    async def one(*args, **kwargs):
        return None

    monkeypatch.setattr(api, "require_profile", profile)
    monkeypatch.setattr(api.db, "one", one)
    with TestClient(app) as client:
        response = client.post("/api/admin/models", headers={"Origin": "http://localhost:3000"}, json={
            "role": "cad", "provider": "openai_compatible",
            "baseUrl": "https://integrate.api.nvidia.com/v1", "modelId": "model/name",
            "apiKeys": ["first-private-key", "second-private-key"],
        })

    assert response.status_code == 400
    assert "Google AI Studio" in response.json()["error"]
