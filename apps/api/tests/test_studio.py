"""Design Studio: edits, chat loop, jobs and the private CAD worker's folder."""
import asyncio
import json
import time
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from forma_api import db, models, workflows
from forma_api.execution import ExecutionFailure, SandboxExpired, VercelExecutor, validate_command
from forma_api.local_execution import FolderExecutor
from forma_api.studio import agent, model as rules, service, spend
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
    assert sketch(good)["features"][0]["inputs"]["profiles"] == [{**good, "id": "1"}]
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
        monkeypatch.setattr(db, "storage", self.storage)
        monkeypatch.setattr(db, "storage_bytes", self.stored)
        self.shelf = {}  # private files
        monkeypatch.setattr(models, "configuration", self.configuration)
        monkeypatch.setattr(models, "turn", self.turn)
        monkeypatch.setattr(service, "run_cad", self.cad)
        monkeypatch.setattr(service, "keep", self.keep)

    async def nothing(self, *args, **kwargs):
        return []

    async def storage(self, path, method="GET", content=None, body=None, **_):
        if method == "DELETE":
            for name in body["prefixes"]:
                self.shelf.pop(name, None)
        elif content is not None:
            self.shelf[path.removeprefix("object/cad-private/")] = content

    async def stored(self, path):
        if path not in self.shelf:
            raise HTTPException(503, "missing")
        return self.shelf[path]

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
    assert "not in the open design" in s.finished["p_reply"] and "model" not in s.finished["p_revision"]
    kept, = s.finished["p_revision"]["drafts"]  # to look at or continue from, but it is never opened by itself
    assert kept["model"]["features"] == [BOX] and kept["verdict"]["opened"] is False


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
    monkeypatch.setattr(agent, "MAX_STEPS", 30)
    s = Studio(monkeypatch, [[("inspect_geometry", {"body": "x"})]] * 100, [])
    await service.drive("j")
    assert "too many steps" in s.finished["p_reply"] and len(s.saved) == agent.MAX_STEPS


async def test_a_request_stops_at_its_budget_and_keeps_the_working_version(monkeypatch):
    looks = [[("inspect_geometry", {"body": "x"})]] * 30
    s = Studio(monkeypatch, [[EDIT], *looks], [report()])
    asked, told = [], []

    async def rest(table, *args, params=None, **kwargs):
        return [{"usd": "0.30"}] * len(asked) if table == "ai_usage" and params["job_id"] == "eq.j" else []
    whole = s.turn

    async def turn(config, messages, *args, **kwargs):
        asked.append(1)
        told.append(sum("most of the budget" in str(m["content"]) for m in messages))
        return await whole(config, messages, *args, **kwargs)
    monkeypatch.setattr(db, "rest", rest)
    monkeypatch.setattr(models, "turn", turn)
    await service.drive("j")
    assert len(asked) == 10 and told == [0] * 8 + [1, 1]  # $3 by default, told once at 80%
    assert "limit for AI use" in s.finished["p_reply"] and "continue from here" in s.finished["p_reply"]
    assert s.finished["p_status"] == "done" and s.finished["p_revision"]["model"]["features"] == [BOX]


async def test_the_length_of_an_answer_follows_the_speed_of_the_model(monkeypatch):
    assert [spend.longest_answer(speed) for speed in (None, 5, 60, 900)] == [16000, 4000, 12000, 32000]
    s = Studio(monkeypatch, [], [])
    clock, asked = [0.0], []
    monkeypatch.setattr(spend.time, "monotonic", lambda: clock[0])

    async def turn(config, messages, tools, max_tokens):
        asked.append(max_tokens)
        clock[0] += 100
        calls = [{"id": "c", "name": "finish" if len(asked) == 3 else "inspect_geometry", "input": {"message": "Done", "body": "x"}}]
        return {"calls": calls, "message": {"role": "assistant", "content": None}, "inputTokens": 10, "outputTokens": 4000}
    monkeypatch.setattr(models, "turn", turn)
    for _ in range(6):
        await service.advance("j", "w")
    assert asked == [16000, 8000, 8000] and s.finished["p_reply"] == "Done"


async def test_a_job_that_never_ends_is_released(monkeypatch):
    released = []

    async def always(**_): return "next"
    async def release(*, job_id): released.append(job_id)
    monkeypatch.setattr(workflows, "advance_studio", always)
    monkeypatch.setattr(workflows, "release_studio", release)
    run = getattr(workflows.studio_workflow, "func", None) or getattr(workflows.studio_workflow, "__wrapped__", workflows.studio_workflow)
    await run(job_id="j", worker="w")
    assert released == ["j"]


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


def holes(*places):
    return {"id": "h", "type": "hole", "inputs": {"face": {"feature": "b", "normal": "+Z"}, "diameter": 4, "positions": [list(p) for p in places]}}


@pytest.mark.parametrize("new,ids", [
    ([(1, 1), (2, 2), (3, 3), (4, 4)], [1, 2, 3, 4]),  # one added at the end
    ([(9, 9), (1, 1), (2, 2), (3, 3)], [4, 1, 2, 3]),  # one added in front
    ([(1, 1), (3, 3)], [1, 3]),  # one removed
    ([(3, 3), (1, 1), (2, 2)], [3, 1, 2]),  # another order
    ([(1, 1), (2, 5), (3, 3)], [1, 2, 3]),  # one moved
    ([(2, 2), (3, 3), (7, 7)], [2, 3, 4]),  # first removed and one added at the end: not the same hole
    ([(1, 5), (3, 3)], [4, 3]),  # which of the first two is left? Not known, so it is a new one
])
def test_holes_keep_their_numbers_when_the_list_changes(new, ids):
    model = rules.apply(rules.empty(), [add({"id": "b", "type": "box", "inputs": {"length": 50, "width": 50, "height": 5}}),
                                        add(holes((1, 1), (2, 2), (3, 3)))])
    changed = rules.apply(model, [{"op": "update_feature", "id": "h", "inputs": {"positions": [list(p) for p in new]}}])
    assert changed["features"][1]["keys"]["positions"]["ids"] == ids
    old = {**model, "features": [{k: v for k, v in f.items() if k != "keys"} for f in model["features"]]}  # saved before numbers existed
    assert rules.apply(old, [{"op": "update_feature", "id": "h", "inputs": {"positions": [list(p) for p in new]}}]) == changed


def test_a_number_is_never_used_again_and_cannot_be_sent_in():
    model = rules.apply(rules.empty(), [add({"id": "b", "type": "box", "inputs": {"length": 50, "width": 50, "height": 5}}),
                                        add({**holes((1, 1), (2, 2)), "keys": {"positions": {"ids": [7, 7], "next": 1}}})])
    assert model["features"][1]["keys"] == {"positions": {"ids": [1, 2], "next": 3}}
    for places, ids in (([(1, 1)], [1]), ([(1, 1), (8, 8)], [1, 3])):
        model = rules.apply(model, [{"op": "update_feature", "id": "h", "inputs": {"positions": [list(p) for p in places]}}])
        assert model["features"][1]["keys"]["positions"]["ids"] == ids
    again = rules.apply(model, [{"op": "remove_feature", "id": "h"}, add(holes((8, 8)))])  # replaced in one step
    assert again["features"][1]["keys"]["positions"]["ids"] == [3]
    assert "keys" not in json.dumps(rules.for_reading(again))


def test_sketch_shapes_and_corners_keep_their_ids():
    def circle(x, d=5):
        return {"kind": "circle", "x": x, "y": 0, "diameter": d}
    def line(*points):
        return {"kind": "polyline", "points": [list(p) for p in points]}
    model = rules.apply(rules.empty(), [add({"id": "s", "type": "sketch", "inputs": {"profiles": [
        circle(0), circle(20), line((0, 9), (9, 9), (9, 19))]}})])
    def ids(m):
        return [p["id"] for p in m["features"][0]["inputs"]["profiles"]]
    assert ids(model) == ["1", "2", "3"]
    changed = rules.apply(model, [{"op": "update_feature", "id": "s", "inputs": {"profiles": [
        circle(40), circle(20), line((0, 9), (5, 5), (9, 9), (9, 19))]}}])
    assert ids(changed) == ["1", "2", "3"]
    assert changed["features"][0]["keys"]["profiles/3/points"]["ids"] == [1, 4, 2, 3]
    fewer = rules.apply(changed, [{"op": "update_feature", "id": "s", "inputs": {"profiles": [circle(20)]}}])
    more = rules.apply(fewer, [{"op": "update_feature", "id": "s", "inputs": {"profiles": [circle(20), circle(60)]}}])
    assert ids(fewer) == ["2"] and ids(more) == ["2", "4"]
    with pytest.raises(rules.EditError, match="same id"):
        rules.apply(model, [{"op": "update_feature", "id": "s", "inputs": {"profiles": [{**circle(1), "id": "a"}, {**circle(9), "id": "a"}]}}])


def test_a_feature_named_only_inside_a_face_id_is_still_in_use():
    model = rules.apply(rules.empty(), [add({"id": "b", "type": "box", "inputs": {"length": 50, "width": 50, "height": 5}}), add(holes((1, 1))),
                                        add({"id": "c", "type": "chamfer", "inputs": {"edges": [{"meets": ["b/z+", "h/1.wall@p.2"]}], "distance": 1}})])
    assert rules.users_of(model, "h") == rules.users_of(model, "p") == ["c"]
    assert rules.users_of(model, "h1") == rules.users_of(model, "wall") == []
    with pytest.raises(rules.EditError, match="still used by c"):
        rules.apply(model, [{"op": "remove_feature", "id": "h"}])


# ---- a build machine can disappear at any moment ---------------------------
class Machines:
    """A cloud where the test decides when a machine dies."""

    def __init__(self, monkeypatch, dies=(), seconds=240):
        self.dies, self.created, self.lifetimes, self.runs, self.alive = list(dies), [], [], 0, set()
        self.design = {"sandbox": None}
        monkeypatch.setattr(service, "executor", lambda: self)
        monkeypatch.setattr(service, "settings", lambda: SimpleNamespace(runtime_version="forma-one", executor="vercel", environment="test"))
        monkeypatch.setattr(service, "cad_seconds", lambda: seconds)

    def event(self, name, moment):
        if self.dies and self.dies[0] == moment:
            self.dies.pop(0)
            self.alive.discard(name)
            raise ConnectionError("the machine is gone")  # what the cloud's own library may raise
        if name not in self.alive:
            raise SandboxExpired("The build environment expired or stopped.")

    async def create(self, name, lifetime=1800):
        self.created.append(name), self.lifetimes.append(lifetime), self.alive.add(name)

    async def stage(self, name, files): self.event(name, "stage")

    async def execute(self, name, operation, timeout, path=""):
        self.runs += 1
        self.event(name, "execute")
        return {"exitCode": 0}

    async def read(self, name, filename):
        self.event(name, "read" if filename == "studio-result.json" else "file")
        return json.dumps({**report(), "files": [{"name": "preview.glb"}]}).encode()


def real_jobs(monkeypatch, studio, machines):
    """The job code with only the database, the AI and the cloud replaced."""
    run, keep = RUN_CAD, KEEP
    monkeypatch.setattr(service, "run_cad", run)
    monkeypatch.setattr(service, "keep", keep)
    before = studio.one

    async def one(table, query, required=True):
        return dict(machines.design) if table == "designs" and required else await before(table, query, required)

    async def update(table, values, **where): machines.design.update(values)
    async def storage(*args, **kwargs): return None
    monkeypatch.setattr(db, "one", one)
    monkeypatch.setattr(db, "update", update)
    monkeypatch.setattr(db, "storage", storage)


RUN_CAD, KEEP = service.run_cad, service.keep


@pytest.mark.parametrize("dies", [["stage"], ["execute"], ["read"], ["file"], ["execute", "execute"], ["stage", "file"]])
async def test_a_lost_machine_is_replaced_and_the_work_is_saved_once(monkeypatch, dies):
    studio = Studio(monkeypatch, [[EDIT], [("finish", {"message": "Made a box"})]], [])
    machines = Machines(monkeypatch, dies)
    real_jobs(monkeypatch, studio, machines)
    for _ in range(12):
        if await service.advance("j", "w") == "done":
            break
    assert studio.finished["p_status"] == "done" and studio.finished["p_reply"] == "Made a box"
    assert [f["id"] for f in studio.finished["p_revision"]["model"]["features"]] == ["box"]
    assert len(machines.created) == len(dies) + 1 and not studio.turns  # the AI was not asked, or paid, again
    assert sum(m["role"] == "tool" for m in studio.messages) == 1


async def test_a_person_s_own_edit_survives_a_lost_machine(monkeypatch):
    studio = Studio(monkeypatch, [], [])
    studio.job.update(kind="evaluate", request={"operations": [add(BOX)]})
    real_jobs(monkeypatch, studio, machines := Machines(monkeypatch, ["execute"]))
    kinds = [await service.advance("j", "w"), await service.advance("j", "w")]
    assert kinds[-1] == "done" and studio.finished["p_status"] == "done" and machines.runs == 2


async def test_a_design_that_stops_every_machine_ends_with_a_clear_message(monkeypatch):
    studio = Studio(monkeypatch, [], [])
    studio.job.update(kind="evaluate", request={"operations": [add(BOX)]})
    real_jobs(monkeypatch, studio, machines := Machines(monkeypatch, ["execute"] * 9))
    for _ in range(9):
        if await service.advance("j", "w") == "done":
            break
    assert studio.finished["p_status"] == "failed" and machines.runs == 3
    assert "stopped 3 times" in studio.finished["p_result"]["message"] and "not changed" in studio.finished["p_result"]["message"]


@pytest.mark.parametrize("kind", ["evaluate", "chat"])
async def test_used_up_cloud_time_is_said_at_once_and_reported(monkeypatch, kind):
    """The cloud answers 402 when the plan has no time left. Another try cannot help."""
    studio = Studio(monkeypatch, [[EDIT], [("finish", {"message": "Made a box"})]], [])
    if kind == "evaluate":
        studio.job.update(kind="evaluate", request={"operations": [add(BOX)]})
    machines, told = Machines(monkeypatch), []
    real_jobs(monkeypatch, studio, machines)

    async def create(name, lifetime=1800):
        machines.created.append(name)
        raise type("SandboxApiError", (Exception,), {"status_code": 402})("HTTP 402: usage limit exceeded")

    async def note(place, kind): told.append(place)
    monkeypatch.setattr(machines, "create", create)
    monkeypatch.setattr(service.alerts, "report", note)
    for _ in range(4):
        if await service.advance("j", "w") == "done":
            break
    said = studio.finished["p_result"]["message"]
    assert studio.finished["p_status"] == "failed" and len(machines.created) == 1
    assert "used all its computer time" in said and "not changed" in said and "stopped" not in said
    assert len(told) == 1 and "cloud plan" in told[0]


async def test_a_machine_near_the_end_of_its_life_is_replaced_before_it_dies(monkeypatch):
    studio = Studio(monkeypatch, [], [])
    real_jobs(monkeypatch, studio, machines := Machines(monkeypatch))
    clock = [1_800_000_000.0]
    monkeypatch.setattr(service, "now", lambda: clock[0])
    job = {"id": "j", "project_id": "0a3456e4-8c0e-416e-ba30-3c26a323a303"}
    for minutes, count in ((0, 1), (10, 1), (12, 1), (4, 2), (1, 2)):  # 26 minutes old: 4 more may not be enough
        clock[0] += minutes * 60
        await service.run_cad(job, {"action": "evaluate"})
        assert len(machines.created) == count, minutes
    assert all(len(name) < 64 for name in machines.created)


async def test_a_long_job_on_a_private_server_gets_a_machine_that_lives_longer(monkeypatch):
    studio = Studio(monkeypatch, [], [])
    real_jobs(monkeypatch, studio, machines := Machines(monkeypatch, seconds=7200))
    await service.run_cad({"id": "j", "project_id": "p"}, {"action": "simulate"})
    assert machines.lifetimes[0] >= 7200 + 600


async def test_a_private_server_really_runs_a_long_job(folder):
    ex = FolderExecutor(str(folder))
    await ex.create("box1", 9000)
    await ex.stage("box1", {"studio.json": b"{}", "identity.json": b"{}"})
    await ex.start_execution("box1", "studio", 7200)
    assert json.loads((folder / "boxes/box1/request.json").read_text())["timeout"] == 7200
    with pytest.raises(ExecutionFailure):
        validate_command("studio", 301)  # the hosted limit stays


async def test_a_worker_that_restarted_in_the_middle_counts_as_a_lost_machine(folder):
    ex = FolderExecutor(str(folder))
    await ex.create("box1")
    await ex.stage("box1", {"studio.json": b"{}", "identity.json": b"{}"})
    task = asyncio.create_task(ex.execute("box1", "studio", 30))
    while not (folder / "boxes/box1/request.json").exists():
        await asyncio.sleep(0.01)
    (folder / "boxes/box1/request.json").unlink()  # taken, and then the worker stopped without an answer
    with pytest.raises(SandboxExpired):
        await task


class Sharing(Machines):
    """Machines with their own saved steps, and a design that needs several runs."""

    def __init__(self, monkeypatch, total, each, dies=()):
        super().__init__(monkeypatch, dies)
        self.total, self.each, self.ready, self.shelf, self.asked, self.answer = total, each, {}, {}, [], None

    async def stage(self, name, files):
        await super().stage(name, files)
        self.asked.append(json.loads(files["studio.json"]))
        self.ready.setdefault(name, int(files.get("uploads/steps.zip", b"0")))

    async def execute(self, name, operation, timeout, path=""):
        await super().execute(name, operation, timeout, path)
        before, self.ready[name] = self.ready[name], min(self.total, self.ready[name] + self.each)
        done = self.ready[name] == self.total
        self.answer = {**report(), "files": [{"name": "preview.glb"}]} if done else {"status": "unfinished", "done": self.ready[name], "total": self.total}
        self.answer["steps"] = self.ready[name] > before
        return {"exitCode": 0}

    async def read(self, name, filename):
        self.event(name, "read")
        return str(self.ready[name]).encode() if filename == "steps.zip" else json.dumps(self.answer).encode()


def sharing(monkeypatch, total, each, dies=()):
    studio = Studio(monkeypatch, [], [])
    studio.job.update(kind="evaluate", request={"operations": [add(BOX)]})
    machines = Sharing(monkeypatch, total, each, dies)
    real_jobs(monkeypatch, studio, machines)

    async def storage(path, method="GET", content=None, **_): machines.shelf[path] = content
    async def stored(path):
        if "object/cad-private/" + path not in machines.shelf:
            raise HTTPException(503, "missing")
        return machines.shelf["object/cad-private/" + path]
    monkeypatch.setattr(db, "storage", storage)
    monkeypatch.setattr(db, "storage_bytes", stored)
    return studio, machines


async def test_a_long_rebuild_continues_from_the_finished_steps(monkeypatch):
    studio, machines = sharing(monkeypatch, 200, 60)
    states = [await service.advance("j", "w") for _ in range(4)]
    assert states == ["next"] * 3 + ["done"] and studio.finished["p_status"] == "done"
    assert studio.saved[1] == "Building the design: 120 of 200 steps are ready" and len(machines.created) == 1
    assert machines.asked[0]["seconds"] == 240 and machines.asked[0]["share"] is True


async def test_a_new_machine_starts_with_the_finished_steps(monkeypatch):
    studio, machines = sharing(monkeypatch, 200, 150)
    assert await service.advance("j", "w") == "next"
    machines.alive.clear()
    assert await service.advance("j", "w") == "done"
    assert len(machines.created) == 2 and machines.runs == 2  # without the saved steps it would need three


async def test_steps_that_cannot_be_kept_only_cost_time(monkeypatch):
    studio, machines = sharing(monkeypatch, 100, 60)

    async def broken(*args, **kwargs): raise ConnectionError("storage is down")
    async def files(path, method="GET", content=None, **_):
        if path.endswith("steps.zip"):
            raise ConnectionError("storage is down")
    monkeypatch.setattr(db, "storage", files)
    monkeypatch.setattr(db, "storage_bytes", broken)
    assert [await service.advance("j", "w") for _ in range(2)] == ["next", "done"] and studio.finished["p_status"] == "done"


async def test_a_step_that_never_fits_ends_with_a_clear_message(monkeypatch):
    studio, machines = sharing(monkeypatch, 200, 0)
    machines.ready = {}
    assert await service.advance("j", "w") == "done"
    assert "needs too long" in studio.finished["p_result"]["message"] and "not changed" in studio.finished["p_result"]["message"]


class Hosted(VercelExecutor):
    """The hosted runner with its connection replaced."""

    def __init__(self, after): self.after, self.key, self.asked = list(after), None, 0

    def sdk_session(self, **_):
        from contextlib import nullcontext
        return nullcontext()

    async def box(self, name):
        if self.after and self.after[0] == "gone":
            raise SandboxExpired("The build environment expired or stopped.")
        return "box"

    async def command(self, box, args, timeout=30):
        if args[0] == "execute":
            self.key = args[args.index("--request-key") + 1]
            raise ConnectionError("dropped")
        assert args == ["inspect", "--request-key", self.key]
        if self.after.pop(0) == "finished":
            return {"exitCode": 0, "requestKey": self.key}
        raise RuntimeError("no receipt")

    async def list_execution_processes(self, name):
        await self.box(name)
        return [{"processId": "1", "status": "running" if self.after[0] == "running" else "exited", "args": ["control.py", self.key]}]


async def test_a_dropped_connection_is_not_a_lost_machine(monkeypatch):
    from forma_api import execution
    async def sleep(_): return None
    monkeypatch.setattr(execution.asyncio, "sleep", sleep)
    assert (await Hosted(["running", "running", "finished"]).execute("m", "studio", 60))["exitCode"] == 0
    for end in (["running", "gone"], ["gone"], ["exited"]):
        with pytest.raises(SandboxExpired):
            await Hosted(end).execute("m", "studio", 60)


async def test_machines_lost_at_200_random_moments_lose_nothing_and_save_nothing_twice(monkeypatch):
    import random
    chance = random.Random(4)
    for _ in range(200):
        turns = [[("edit_design", {"operations": [add({**BOX, "id": f"box{n}"})]})] for n in range(3)] + [[("finish", {"message": "Done"})]]
        studio, finished = Studio(monkeypatch, turns, []), []
        machines = Machines(monkeypatch, [chance.choice(["stage", "execute", "read", "file"]) for _ in range(2)])
        real_jobs(monkeypatch, studio, machines)
        calm, event = [chance.randint(0, 6)], machines.event

        def sometimes(name, moment, calm=calm, event=event, machines=machines):
            """The next loss waits a random time."""
            if machines.dies and calm[0] <= 0:
                machines.dies[0] = moment
                calm[0] = chance.randint(0, 6)
            elif machines.dies:
                calm[0] -= 1
                kept, machines.dies = machines.dies, []
                event(name, moment)
                machines.dies = kept
                return
            event(name, moment)
        machines.event = sometimes
        rpc = studio.rpc

        async def counted(name, data, rpc=rpc, finished=finished):
            finished += [data] if name == "finish_design_job" else []
            return await rpc(name, data)
        monkeypatch.setattr(db, "rpc", counted)
        for _ in range(30):
            if await service.advance("j", "w") == "done":
                break
        assert len(finished) == 1 and finished[0]["p_status"] == "done"
        assert [f["id"] for f in finished[0]["p_revision"]["model"]["features"]] == ["box0", "box1", "box2"]
        assert not studio.turns and len(machines.created) == 3 - len(machines.dies)
