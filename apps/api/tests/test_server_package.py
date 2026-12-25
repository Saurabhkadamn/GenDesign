"""Running on one server without Vercel: daily tasks, the clock for switching off, and the installer."""
import asyncio
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from forma_api import activity, api, backup
from forma_api.providers.openai_compatible import is_private_endpoint  # noqa: F401  the package test depends on it
from forma_api.services import local_scheduler

DEPLOY = Path(__file__).parents[3] / "deploy"
ANSWERS = {"URL": "https://abc.supabase.co", "PUBLIC_KEY": "sb_publishable_x", "SECRET_KEY": "sb_secret_x", "SITE": "1-2-3-4.sslip.io",
           "DATABASE": "postgresql://postgres.abc:[YOUR-PASSWORD]@aws-1-ap-south-1.pooler.supabase.com:5432/postgres", "PASSWORD": "p@ss/w#rd$1", "OLD_KEY": ""}


def on_server(monkeypatch, folder, executor="local"):
    monkeypatch.setattr(activity, "settings", lambda: SimpleNamespace(executor=executor, work_dir=str(folder)))
    monkeypatch.setattr(activity, "_last", -1000.0)


def test_use_is_noted_on_a_private_server_only(monkeypatch, tmp_path):
    on_server(monkeypatch, tmp_path, "vercel")
    activity.seen()
    assert not (tmp_path / "last-activity").exists()
    on_server(monkeypatch, tmp_path)
    activity.seen()
    assert time.time() - (tmp_path / "last-activity").stat().st_mtime < 5


def test_a_missing_folder_never_stops_a_request(monkeypatch, tmp_path):
    on_server(monkeypatch, tmp_path / "gone")
    activity.seen()


async def test_a_long_job_counts_as_use_the_whole_time(monkeypatch, tmp_path):
    on_server(monkeypatch, tmp_path)
    monkeypatch.setattr(activity, "EVERY", 0.01)
    async with activity.busy():
        await asyncio.sleep(0.05)
        os.utime(tmp_path / "last-activity", (1, 1))
        await asyncio.sleep(0.1)
        assert (tmp_path / "last-activity").stat().st_mtime > 1000
    os.utime(tmp_path / "last-activity", (1, 1))
    await asyncio.sleep(0.05)
    assert (tmp_path / "last-activity").stat().st_mtime == 1


@pytest.mark.parametrize("today_exists", [True, False])
async def test_the_daily_tasks_run_once_a_day_without_a_timer(monkeypatch, today_exists):
    copies, ran = [f"{datetime.now(timezone.utc):%Y-%m-%d}.json.gz"] if today_exists else ["2020-01-01.json.gz"], []

    async def names(): return copies
    async def tasks():
        ran.append(1)
        copies.append(f"{datetime.now(timezone.utc):%Y-%m-%d}.json.gz")

    async def sleep(seconds, real=asyncio.sleep):
        await real(0)
        if len(slept) == 3:
            raise asyncio.CancelledError
        slept.append(seconds)
    slept = []
    monkeypatch.setattr(backup, "names", names)
    monkeypatch.setattr(api, "daily_tasks", tasks)
    monkeypatch.setattr(local_scheduler.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await local_scheduler.every_day()
    assert len(ran) == (0 if today_exists else 1) and slept == [3600] * 3


async def test_a_failed_look_does_not_end_the_daily_tasks(monkeypatch):
    looked = []

    async def names():
        looked.append(1)
        raise ConnectionError

    async def sleep(seconds):
        if len(looked) == 3:
            raise asyncio.CancelledError
    monkeypatch.setattr(backup, "names", names)
    monkeypatch.setattr(local_scheduler.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await local_scheduler.every_day()
    assert len(looked) == 3


def installer():
    spec = importlib.util.spec_from_file_location("make_env", DEPLOY / "aws/make_env.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_installer_writes_safe_settings():
    from psycopg.conninfo import conninfo_to_dict
    made = installer()
    assert made.problem(ANSWERS) is None
    values = made.settings(ANSWERS, 8)
    assert conninfo_to_dict(values["SUPABASE_DATABASE_URL"])["password"] == ANSWERS["PASSWORD"]
    assert not any(c in value for value in values.values() for c in "$# '\"\n")  # nothing that a settings file would read differently
    assert values["CAD_MEMORY"] == "6g" and values["FORMA_ALLOWED_ORIGINS"] == "https://1-2-3-4.sslip.io"
    assert values["MODEL_ENCRYPTION_KEY"] != made.settings(ANSWERS, 8)["MODEL_ENCRYPTION_KEY"]


def test_the_values_of_an_existing_installation_can_be_copied():
    from psycopg.conninfo import conninfo_to_dict
    made, key = installer(), "A" * 43 + "="
    old = {**ANSWERS, "PASSWORD": "", "OLD_KEY": key,
           "DATABASE": "postgresql://postgres.abc:p%40ss%2Fw@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"}
    assert made.problem(old) is None
    values = made.settings(old, 8)
    database = conninfo_to_dict(values["SUPABASE_DATABASE_URL"])
    assert (database["password"], database["port"]) == ("p@ss/w", "5432") and values["MODEL_ENCRYPTION_KEY"] == key


def test_a_finished_database_needs_no_password():
    made = installer()
    old = {**ANSWERS, "DATABASE": "", "PASSWORD": "", "OLD_KEY": "A" * 43 + "="}
    assert made.problem(old) is None and made.settings(old, 8)["SUPABASE_DATABASE_URL"] == ""
    done = subprocess.run([sys.executable, DEPLOY / "onprem/setup_database.py"], capture_output=True, text=True, cwd=DEPLOY.parent / "apps/api",
                          env={**os.environ, "SUPABASE_DATABASE_URL": "", "PYTHONPATH": "."})
    assert done.returncode == 0 or "max()" in done.stderr, done.stderr  # the migrations are only beside it in the image


@pytest.mark.parametrize("change, said", [
    ({"URL": "abc"}, "project address"), ({"SECRET_KEY": ""}, "Both keys"), ({"SITE": "https://x.com"}, "without https"), ({"SITE": ".sslip.io"}, "must be a name"),
    ({"PASSWORD": ""}, "password is missing"), ({"DATABASE": ""}, "saved AI keys are lost"), ({"OLD_KEY": "short"}, "44 characters"), ({"OLD_KEY": "YWJj"}, "44 characters"),
    ({"DATABASE": "postgresql://postgres:x@db.abc.supabase.co:5432/postgres"}, "pooler"), ({"DATABASE": "hello"}, "postgresql://")])
def test_the_installer_explains_a_wrong_answer(change, said):
    assert said in installer().problem({**ANSWERS, **change})


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a Unix shell")
@pytest.mark.parametrize("idle, on, limit, off", [(40, 100, "30", True), (10, 100, "30", False), (None, 100, "30", True), (None, 10, "30", False),
                                                  (500, 10, "30", False), (500, 900, "0", False), (50, 900, "", True), (50, 900, "60", False)])
def test_the_server_switches_off_only_when_nobody_uses_it(tmp_path, idle, on, limit, off):
    """idle: minutes since the last use, None when the API does not answer. on: minutes since the server started."""
    for name in ("aws", "onprem", "bin"):
        (tmp_path / name).mkdir()
    shutil.copy(DEPLOY / "aws/switch-off.sh", tmp_path / "aws")
    (tmp_path / "onprem/.env").write_text(f"SWITCH_OFF_MINUTES={limit}\n" if limit else "A=1\n")
    (tmp_path / "uptime").write_text(f"{on * 60}.5 1.0\n")
    answer = "exit 1" if idle is None else f"echo {int(time.time()) - idle * 60}"
    for name, text in (("docker", answer), ("who", "exit 0")):
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{text}\n", newline="\n")
        (tmp_path / "bin" / name).chmod(0o755)
    done = subprocess.run([shutil.which("sh"), "-c", 'PATH="$PWD/bin:$PATH"; export PATH; sh aws/switch-off.sh'], cwd=tmp_path, capture_output=True, text=True,
                          env={**os.environ, "UPTIME_FILE": "../uptime", "SWITCH_OFF_COMMAND": "echo SWITCHED-OFF"})
    assert done.returncode == 0, done.stderr
    assert ("SWITCHED-OFF" in done.stdout) == off, done.stdout
