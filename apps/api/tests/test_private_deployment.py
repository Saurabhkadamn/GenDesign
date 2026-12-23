"""Settings that only matter when Forma runs on a company's own servers."""
from forma_api import config, db


def test_self_hosted_keys_also_go_in_authorization():
    assert db.key_headers("eyJhbGciOi.test") == {"apikey": "eyJhbGciOi.test", "Authorization": "Bearer eyJhbGciOi.test"}


def test_a_user_token_always_wins():
    assert db.key_headers("eyJhbGciOi.test", "user")["Authorization"] == "Bearer user"


def test_hosted_secret_keys_stay_out_of_authorization():
    assert db.key_headers("sb_secret_test") == {"apikey": "sb_secret_test"}


def test_engine_identity_comes_from_the_private_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("FORMA_EXECUTOR", "local")
    monkeypatch.setenv("FORMA_WORK_DIR", str(tmp_path))
    assert config.private_runtime() == ""
    (tmp_path / "runtime-version").write_text("forma-abc\n", encoding="utf-8")
    assert config.private_runtime() == "forma-abc"
    monkeypatch.setenv("FORMA_EXECUTOR", "vercel")
    assert config.private_runtime() == ""
