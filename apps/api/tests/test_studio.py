"""Design Studio: edits, chat loop, jobs and the private CAD worker's folder."""
import asyncio
import json
import time
from types import SimpleNamespace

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
                              ([{"op": "fly"}], "not an edit"), ([{"op": "add_feature"}], "has no 'feature'"), (["text"], "incomplete"), ("text", "between 1 and 200"),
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


def test_a_wrong_sketch_shape_is_answered_with_the_right_form():
    def sketch(*shapes):
        return rules.apply(rules.empty(), [add({"id": "s", "type": "sketch", "name": "s", "inputs": {"profiles": list(shapes)}})])
    good = {"kind": "slot", "x": 0, "y": 0, "length": 30, "width": 9}
    assert sketch(good)["features"][0]["inputs"]["profiles"] == [good]
    for wrong in ({"type": "slot", "length": 30, "width": 9}, {"slot": {"length": 30}}, {"kind": ["slot"]}):
        with pytest.raises(rules.EditError, match='needs a kind, for example {"kind":"slot"'):
            sketch(wrong)
    with pytest.raises(rules.EditError, match="a slot has no value 'height'. It has: x, y, length"):
        sketch({**good, "height": 3})
    assert '{"kind":"slot"' in agent.SYSTEM


PRICE = {"input": 1, "cached": 0.1, "output": 10}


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
        return {"design_jobs": self.job, "designs": None, "app_settings": {"settings": {"aiPrices": {"test": PRICE}}}}.get(table)

    async def rpc(self, name, data):
        if name == "save_design_job":
            self.job["state"] = json.loads(json.dumps(data["p_state"]))  # it must survive the database
            self.saved.append(data["p_progress"])
        if name == "finish_design_job":
            self.finished = data
        if name == "reserve_ai":
            return {"id": 1, "tokens": data["p_tokens"]}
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


async def test_a_cut_off_answer_is_continued_and_not_taken_as_the_end(monkeypatch):
    s = Studio(monkeypatch, [[("finish", {"message": "Done"})]], [])
    whole, first = s.turn, []

    async def turn(config, *args, **kwargs):
        first.append(config["think_least"])
        if len(first) == 1:
            return {"calls": [], "cut": True, "message": {"role": "assistant", "content": "I will make a"}}
        return await whole(config, *args, **kwargs)
    monkeypatch.setattr(models, "turn", turn)
    await service.drive("j")
    assert first == [False, True] and s.finished["p_reply"] == "Done" and any("cut off" in (m["content"] or "") for m in s.messages)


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
        return {"design_jobs": studio.job, "design_files": row, "app_settings": {"settings": {"aiPrices": {"test": PRICE}}}}.get(table)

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


SHEET = {"id": "part", "componentId": "box", "title": "Box", "dimensions": [
    {"id": "d1", "viewId": "top", "kind": "distance", "axis": "X", "reference": {"kind": "plane", "part": "box", "ref": {"normal": "+X"}},
     "secondReference": {"kind": "plane", "part": "box", "ref": {"normal": "-X"}}}]}


def test_drawings_calculations_and_part_numbers_are_part_of_the_design():
    line = {"name": "stress", "expression": "5000/50", "unit": "MPa"}
    model = rules.apply(rules.empty(), [add(BOX), {"op": "set_drawing", "drawing": SHEET},
                                        {"op": "set_calculation", "calculation": {"id": "bolt", "title": "Bolt", "lines": [line]}},
                                        {"op": "set_body", "body": {"id": "box", "partNumber": "SV-1", "revision": "A"}}])
    assert model["drawings"][0]["paper"] == "A3" and len(model["drawings"][0]["views"]) == 4
    assert rules.check(json.loads(json.dumps(model)))["drawings"] == model["drawings"]
    assert rules.apply(model, [{"op": "remove_drawing", "id": "part"}, {"op": "remove_calculation", "id": "bolt"}])["drawings"] == []
    for operation, words in [({"op": "set_drawing", "drawing": {"id": "x", "views": [{"id": "a", "kind": "side"}]}}, "Drawing 'x'"),
                             ({"op": "set_drawing", "drawing": {**SHEET, "dimensions": [{**SHEET["dimensions"][0], "viewId": "no"}]}}, "unknown drawing view"),
                             ({"op": "set_calculation", "calculation": {"id": "c", "lines": []}}, "between 1 and 100 lines"),
                             ({"op": "set_calculation", "calculation": {"id": "c", "lines": [line, line]}}, "same name twice"),
                             ({"op": "set_body", "body": {"id": "box", "partNumber": 5}}, "must be text")]:
        with pytest.raises(rules.EditError, match=words):
            rules.apply(model, [operation])


async def test_updating_drawings_saves_them_with_a_new_version(monkeypatch):
    fake = Studio(monkeypatch, [], [{"status": "done", "sheets": [{"id": "part", "issues": []}], "files": []}])
    base = {"number": 3, "model": rules.apply(rules.empty(), [add(BOX)]), "report": {"ok": True}, "changes": None,
            "files": {"preview.glb": "a", "topology.json": "b", "drawing-old.pdf": "c"}}

    async def current(project, number=None):
        return base

    async def keep(job, result, read):
        return {"drawings.json": "n"}
    monkeypatch.setattr(service, "current", current)
    monkeypatch.setattr(service, "keep", keep)
    fake.job.update(kind="draw", base_number=3, request={"sheets": [SHEET], "name": "Rig"})
    assert await service.advance("j", "w") == "done"
    saved = fake.finished["p_revision"]
    assert saved["files"] == {"preview.glb": "a", "topology.json": "b", "drawings.json": "n"} and saved["report"] == base["report"]
    assert saved["model"]["drawings"][0]["id"] == "part" and fake.requests[0]["action"] == "draw" and fake.requests[0]["name"] == "Rig"


async def test_the_model_can_make_drawings(monkeypatch):
    fake = Studio(monkeypatch, [[("edit_design", {"operations": [add(BOX), {"op": "set_drawing", "drawing": SHEET}]})], [("make_drawings", {})],
                                [("finish", {"message": "Box with a drawing."})]],
                  [report(), {"status": "done", "sheets": [{"id": "part", "issues": [], "dimensions": ["top distance: 10"]}], "files": []}])
    names = iter(({"preview.glb": "1"}, {"drawings.json": "2"}))

    async def keep(job, result, read):
        return next(names)
    monkeypatch.setattr(service, "keep", keep)
    while await service.advance("j", "w") != "done":
        pass
    assert fake.finished["p_revision"]["files"] == {"preview.glb": "1", "drawings.json": "2"}
    assert "top distance: 10" in json.dumps(fake.messages)


async def test_a_long_text_brief_is_read_in_parts(monkeypatch):
    words = "Größe 50 mm\n" * 2000
    row = {"id": "f", "stored_name": "x.txt", "name": "brief.txt", "bytes": 1, "summary": {"kind": "text"}}

    async def one(table, query, required=True):
        return row

    async def content(path):
        return words.encode("cp1252")
    monkeypatch.setattr(db, "one", one)
    monkeypatch.setattr(db, "storage_bytes", content)
    got, start = "", 0
    while start is not None:
        part = await agent.upload({"project_id": "p"}, {}, {"file": "x.txt", "from": start})
        assert len(json.dumps(part, ensure_ascii=False)) < 24000
        got, start = got + part["text"], part.get("continueFrom")
    assert got == words
    with pytest.raises(rules.EditError, match="not plain text"):
        service.readable(b"PK\0\0")


async def test_links_are_asked_for_in_one_call(monkeypatch):
    calls = []

    async def storage(path, method="GET", body=None):
        calls.append(path)
        return [{"path": p, "signedURL": f"https://s/{p}?token=1"} for p in reversed(body["paths"])]
    monkeypatch.setattr(db, "storage", storage)
    assert await service.links({"drawings.json": "a", "drawing-x.pdf": "b"}) == {
        "drawings.json": "https://s/a?token=1", "drawing-x.pdf": "https://s/b?token=1&download=drawing-x.pdf"}
    assert await service.links({}) == {} and len(calls) == 1


async def test_a_machine_from_before_an_engine_update_is_not_used_again(monkeypatch):
    """The old machine still answers after an update, but its engine refuses jobs made for the new one."""
    project, design, created, staged = "0a3456e4-8c0e-416e-ba30-3c26a323a303", {"sandbox": None}, [], []

    class Cloud:
        async def create(self, name, lifetime=1800): created.append(name)
        async def stage(self, name, files): staged.append((name, json.loads(files["identity.json"])["runtime"]))
        async def execute(self, name, operation, timeout, path=""): return {"exitCode": 0}
        async def read(self, name, filename): return b'{"status": "done"}'

    async def one(table, params, **_): return dict(design)
    async def update(table, values, **_): design.update(values)
    monkeypatch.setattr(service.db, "one", one)
    monkeypatch.setattr(service.db, "update", update)
    monkeypatch.setattr(service, "executor", lambda: Cloud())

    async def job(version):
        monkeypatch.setattr(service, "settings", lambda: SimpleNamespace(runtime_version=version, executor="vercel"))
        await service.run_cad({"id": "j", "project_id": project}, {"action": "evaluate"})

    design["sandbox"] = "forma-studio-0a3456e48c0e416eba30-18d7011b"  # a name from before versions were in it
    for version in ("forma-one", "forma-one", "forma-two"):
        await job(version)
    assert len(created) == 2 and design["sandbox"] == created[-1]
    assert staged == [(created[0], "forma-one"), (created[0], "forma-one"), (created[1], "forma-two")]
    assert all(len(name) < 64 for name in created)
