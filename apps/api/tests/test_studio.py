"""Design Studio: edits, chat loop, jobs and the private CAD worker's folder."""
import asyncio
import json
import time

import pytest

from forma_api import db, models
from forma_api.execution import ExecutionFailure
from forma_api.local_execution import FolderExecutor
from forma_api.studio import agent, model as rules, service
from forma_api.tracing import sanitize

BOX = {"id": "box", "type": "box", "inputs": {"length": 10, "width": 10, "height": 10}}


def add(feature):
    return {"op": "add_feature", "feature": feature}


def test_edits_do_not_change_the_old_design_and_explain_mistakes():
    base = rules.apply(rules.empty(), [add(BOX)])
    after = rules.apply(base, [{"op": "update_feature", "id": "box", "inputs": {"height": 20, "position": [0, 0, 5]}},
                               {"op": "set_parameter", "parameter": {"name": "a", "value": 1}}])
    assert base["features"][0]["inputs"]["height"] == 10 and after["features"][0]["inputs"]["height"] == 20
    back = rules.apply(after, [{"op": "update_feature", "id": "box", "inputs": {"position": None}}])
    assert "position" not in back["features"][0]["inputs"]
    for operations, words in [([add(BOX)], "used twice"), ([{"op": "remove_feature", "id": "x"}], "no feature 'x'"),
                              ([{"op": "fly"}], "not an edit"), ([{"op": "add_feature"}], "incomplete"), ("text", "between 1 and 200"),
                              ([add({"id": "f", "type": "fillet", "inputs": {"edges": [{"feature": "box"}]}})], "needs a value for radius"),
                              ([add({"id": "e", "type": "extrude", "inputs": {"sketch": "box"}})], "must point to a sketch")]:
        with pytest.raises(rules.EditError, match=words):
            rules.apply(base, operations)


def test_a_used_feature_cannot_be_removed_and_order_is_kept():
    base = rules.apply(rules.empty(), [add({"id": "s", "type": "sketch", "inputs": {"profiles": [{"kind": "circle", "diameter": 5}]}}),
                                       add({"id": "e", "type": "extrude", "inputs": {"sketch": "s"}})])
    with pytest.raises(rules.EditError, match="still used by e"):
        rules.apply(base, [{"op": "remove_feature", "id": "s"}])
    with pytest.raises(rules.EditError, match="does not exist before it"):
        rules.apply(base, [{"op": "move_feature", "id": "e", "after": ""}])


class Studio:
    """Database, model and CAD stand-ins around the real job code."""

    def __init__(self, monkeypatch, turns, results):
        self.turns, self.results, self.saved, self.finished, self.requests = list(turns), list(results), [], None, []
        self.job = {"id": "j", "project_id": "p", "base_number": 0, "kind": "chat", "request": {"message": "Make a box"}, "state": {}}
        monkeypatch.setattr(db, "rpc", self.rpc)
        monkeypatch.setattr(db, "one", self.one)
        monkeypatch.setattr(db, "rest", self.nothing)
        monkeypatch.setattr(models, "configuration", self.configuration)
        monkeypatch.setattr(models, "turn", self.turn)
        monkeypatch.setattr(service, "run_cad", self.cad)
        monkeypatch.setattr(service, "keep", self.keep)

    async def nothing(self, *args, **kwargs):
        return []

    async def configuration(self, role):
        return {"model_id": "test"}

    async def one(self, table, query, required=True):
        return {"design_jobs": self.job, "designs": None}.get(table)

    async def rpc(self, name, data):
        if name == "save_design_job":
            self.job["state"] = json.loads(json.dumps(data["p_state"]))  # it must survive the database
            self.saved.append(data["p_progress"])
        if name == "finish_design_job":
            self.finished = data
        return True

    async def turn(self, config, messages, tools, max_tokens):
        self.messages = messages
        calls = [{"id": f"c{i}", "name": n, "input": v} for i, (n, v) in enumerate(self.turns.pop(0))]
        return {"calls": calls, "message": {"role": "assistant", "content": None, "tool_calls": [{"id": c["id"]} for c in calls]}}

    async def cad(self, job, request, files=()):
        self.requests.append(request)
        return self.results.pop(0), None

    async def keep(self, job, result, read):
        return {}


def report(ok=True):
    return {"status": "done", "ok": ok, "parameters": {}, "features": [{"id": "box", "name": "box", "type": "box",
            "status": "ok" if ok else "error", "message": "Too large"}], "bodies": {}, "checks": [], "interference": {"status": "passed", "clashes": []}}


EDIT = ("edit_design", {"operations": [add(BOX)]})


async def test_chat_saves_the_design_that_works(monkeypatch):
    s = Studio(monkeypatch, [[EDIT], [("finish", {"message": "Done.\nDetails"})]], [report()])
    await service.drive("j")
    assert s.finished["p_status"] == "done" and s.finished["p_revision"]["model"]["features"] == [BOX]
    assert s.finished["p_revision"]["message"] == "Done." and s.finished["p_reply"] == "Done.\nDetails"


async def test_chat_never_saves_a_failing_design(monkeypatch):
    stubborn = [[("finish", {"message": "Finished"})]] * 4
    s = Studio(monkeypatch, [[EDIT], *stubborn], [report(ok=False)])
    await service.drive("j")
    assert s.finished["p_revision"] is None and "was not saved" in s.finished["p_reply"]


async def test_a_wrong_edit_goes_back_to_the_model(monkeypatch):
    wrong = ("edit_design", {"operations": [{"op": "remove_feature", "id": "ghost"}]})
    s = Studio(monkeypatch, [[wrong, ("unknown_tool", {})], [("ask_user", {"question": "How long?"})]], [])
    await service.drive("j")
    answers = [m["content"] for m in s.messages if m["role"] == "tool"]
    assert "no feature 'ghost'" in answers[0] and "no tool 'unknown_tool'" in answers[1]
    assert s.finished["p_reply"] == "How long?" and s.finished["p_revision"] is None


async def test_chat_stops_after_too_many_steps(monkeypatch):
    s = Studio(monkeypatch, [[("inspect_geometry", {"body": "x"})]] * 100, [])
    await service.drive("j")
    assert "too many steps" in s.finished["p_reply"] and len(s.saved) == agent.MAX_STEPS


async def test_model_failure_is_told_to_the_user(monkeypatch):
    s = Studio(monkeypatch, [], [])

    async def down(*args, **kwargs):
        raise models.ModelFailure("overloaded", "The model is busy.")
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(models, "turn", down)
    monkeypatch.setattr(service.asyncio, "sleep", sleep)
    await service.drive("j")
    assert waits == [20, 40, 60, 60]
    assert s.finished["p_status"] == "failed" and s.finished["p_reply"] == "The model is busy. The design was not changed."


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
LOOK = ("read_upload", {"file": "x.png"})


def picture(monkeypatch, studio, size=28):
    row = {"stored_name": "x.png", "name": "sketch.png", "bytes": size, "summary": {"kind": "image", "width": 4, "height": 3}}

    async def one(table, query, required=True):
        return {"design_jobs": studio.job, "design_files": row}.get(table)

    async def stored(path):
        assert path == "studio/p/uploads/x.png"
        return PNG
    monkeypatch.setattr(db, "one", one)
    monkeypatch.setattr(db, "storage_bytes", stored)


async def test_the_model_sees_an_uploaded_picture_after_all_tool_answers(monkeypatch):
    s = Studio(monkeypatch, [[LOOK, LOOK, ("unknown_tool", {})], [("finish", {"message": "It is a shaft."})]], [])
    picture(monkeypatch, s)
    await service.drive("j")
    assert [m["role"] for m in s.messages[-5:]] == ["assistant", "tool", "tool", "tool", "user"]  # shown once
    assert s.messages[-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,iVBOR")
    assert "picture" not in s.messages[-1] and "base64" not in json.dumps(s.job["state"])
    assert "base64" not in json.dumps(sanitize(s.messages))


async def test_a_model_without_sight_makes_the_assistant_say_so(monkeypatch):
    s = Studio(monkeypatch, [[LOOK], [("finish", {"message": "Please type the sizes."})]], [])
    picture(monkeypatch, s)

    async def blind(config, messages, tools, max_tokens):
        if any(isinstance(m["content"], list) for m in messages):
            raise models.ModelFailure("provider", "Rejected (HTTP 400).")
        return await s.turn(config, messages, tools, max_tokens)
    monkeypatch.setattr(models, "turn", blind)
    await service.drive("j")
    assert s.finished["p_reply"] == "Please type the sizes." and "did not accept it" in s.messages[-1]["content"]


async def test_a_huge_picture_is_refused_with_advice(monkeypatch):
    s = Studio(monkeypatch, [[LOOK], [("finish", {"message": "Too big."})]], [])
    picture(monkeypatch, s, size=agent.MAX_PICTURE + 1)
    await service.drive("j")
    assert "larger than 5 MB" in s.messages[-1]["content"]


@pytest.mark.parametrize("executor,value,seconds", [("local", "", 240), ("local", "1800", 1800), ("local", "x", 240),
                                                    ("local", "999999", 7200), ("vercel", "1800", 240)])
def test_only_a_private_server_may_give_cad_more_time(monkeypatch, executor, value, seconds):
    monkeypatch.setenv("FORMA_CAD_SECONDS", value)
    monkeypatch.setattr(service, "settings", lambda: type("S", (), {"executor": executor}))
    assert service.cad_seconds() == seconds


# ---- private worker folder -------------------------------------------------
@pytest.fixture
def folder(tmp_path):
    (tmp_path / "workers").mkdir()
    (tmp_path / "workers/w.alive").touch()
    return tmp_path


async def test_folder_worker_round_trip(folder):
    ex = FolderExecutor(str(folder))
    await ex.create("box1")
    await ex.stage("box1", {"studio.json": b"{}", "identity.json": b"{}"})
    task = asyncio.create_task(ex.execute("box1", "studio", 30))
    box = folder / "boxes/box1"
    while not (box / "request.json").exists():
        await asyncio.sleep(0.01)
    request = json.loads((box / "request.json").read_text())
    (box / "request.json").rename(box / "running.json")
    (box / "output/studio-result.json").write_text('{"ok": 1}')
    (box / "receipt.json").write_text(json.dumps({"exitCode": 0, "processId": request["id"], "requestKey": ""}))
    (box / "running.json").unlink()
    assert (await task)["exitCode"] == 0
    assert await ex.read("box1", "studio-result.json") == b'{"ok": 1}'
    for name in ("../box.json", "receipt.json/..", "/etc/passwd"):
        with pytest.raises(ExecutionFailure):
            await ex.read("box1", name)


async def test_a_job_taken_between_two_looks_is_still_running(folder, monkeypatch):
    """The worker renames request.json to running.json; the API once reported that moment as a failure."""
    from pathlib import Path
    ex = FolderExecutor(str(folder))
    await ex.create("box1")
    await ex.stage("box1", {"studio.json": b"{}", "identity.json": b"{}"})
    await ex.start_execution("box1", "studio", 30)
    box, read, moved = folder / "boxes/box1", Path.read_text, []

    def racing(path, *args, **kwargs):
        try:
            return read(path, *args, **kwargs)
        finally:
            if path.name == "running.json" and not moved:
                moved.append((box / "request.json").rename(box / "running.json"))
    monkeypatch.setattr(Path, "read_text", racing)
    assert (await ex.inspect_execution("box1", "p"))["status"] == "running" and moved


async def test_a_job_left_over_from_a_restart_is_stopped_first(folder):
    ex = FolderExecutor(str(folder))
    await ex.create("box1")
    await ex.stage("box1", {"studio.json": b"{}", "identity.json": b"{}"})
    await ex.start_execution("box1", "studio", 30)
    box = folder / "boxes/box1"
    (box / "request.json").rename(box / "running.json")
    task = asyncio.create_task(ex.stage("box1", {"studio.json": b"new", "identity.json": b"{}"}))
    while not (box / "cancel").exists():
        await asyncio.sleep(0.01)
    (box / "receipt.json").write_text("{}")  # what the worker does when it is told to stop
    (box / "running.json").unlink()
    await task
    assert (box / "workspace/studio.json").read_bytes() == b"new"
    assert not (box / "cancel").exists() and not (box / "receipt.json").exists()


async def test_unsafe_names_are_refused(folder):
    ex = FolderExecutor(str(folder))
    with pytest.raises(ExecutionFailure):
        await ex.create("../outside")
    await ex.create("box1")
    with pytest.raises(ExecutionFailure):
        await ex.stage("box1", {"../../evil.py": b"x"})


async def test_a_stopped_worker_is_reported_but_waking_up_is_not(folder, monkeypatch):
    import os
    from forma_api import local_execution
    old = time.time() - 600
    os.utime(folder / "workers/w.alive", (old, old))
    ex = FolderExecutor(str(folder))
    ex.worker_seen()  # first look after sleep: wait
    monkeypatch.setattr(local_execution, "SECOND_LOOK", -1)
    with pytest.raises(ExecutionFailure, match="No CAD worker"):
        ex.worker_seen()
