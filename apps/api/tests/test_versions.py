"""A good version is never replaced by a worse one, and no working version is lost."""
import json
import random

import pytest

from forma_api import db, models
from forma_api.studio import agent, model as rules, service, versions
from test_studio import BOX, Studio, add


def made(ok=True, checks=(), clashes=(), things=("plate", "bolt", "width"), status="passed", calculations=(), untested=None):
    return versions.facts({"ok": ok, "parameters": {}, "bodies": {name: {} for name in things}, "features": [], "instances": [],
                           "checks": [{"id": i, "name": i.title(), "status": s, "expression": e} for i, s, e in checks],
                           "interference": {"status": status, "clashes": [{"a": a, "b": b, "allowed": allowed} for a, b, allowed in clashes],
                                            **({} if untested is None else {"untested": untested})},
                           "calculations": [{"id": i, "ok": good} for i, good in calculations]})


GOOD, BAD, UNKNOWN = ("wall", "passed", "width >= 3"), ("wall", "failed", "width >= 3"), ("wall", "not_checked", "width >= 3")
OTHER, OTHER_BAD = ("mass", "passed", "mass(plate) < 2"), ("mass", "failed", "mass(plate) < 2")


@pytest.mark.parametrize("before,after,word", [
    (made(), made(ok=False), "fail"),
    (made(checks=[GOOD]), made(checks=[BAD]), "Wall' fails now"),
    (made(checks=[GOOD]), made(), "Wall' was removed"),
    (made(checks=[GOOD]), made(checks=[UNKNOWN]), "no longer be tested"),
    (made(checks=[UNKNOWN]), made(checks=[BAD]), "fails now"),
    (made(), made(clashes=[("plate", "bolt", False)]), "plate and bolt overlap"),
    (made(checks=[GOOD, OTHER_BAD]), made(checks=[OTHER_BAD]), "removed"),
    (made(calculations=[("beam", True)]), made(calculations=[("beam", False)]), "'beam' has an error")])
def test_a_worse_version_is_recognised_with_the_reason(before, after, word):
    assert any(word in reason for reason in versions.worse(before, after))
    assert not versions.worse(after, before) or not after["ok"]


@pytest.mark.parametrize("before,after", [
    (None, made(checks=[BAD])),  # there was nothing before
    (made(ok=False), made(checks=[BAD])),
    (made(checks=[BAD]), made(checks=[BAD])),
    (made(checks=[BAD, OTHER]), made(checks=[GOOD, OTHER_BAD])),  # one better, one worse
    (made(checks=[GOOD]), made(checks=[GOOD, OTHER_BAD])),  # a new rule shows an old problem
    (made(checks=[OTHER]), made(things=("bolt", "width"))),  # the part and the rule about it are both gone
    (made(), made(things=("plate", "bolt", "width", "nut"), clashes=[("nut", "plate", False)])),  # a new part, not placed well yet
    (made(), made(clashes=[("plate", "bolt", True)])),
    (made(), made(status="not_checked"))])  # a larger design can be too large for the time of the overlap test
def test_an_unfinished_version_is_not_worse(before, after):
    assert versions.worse(before, after) == []


CLASH = ("plate", "bolt", False)


@pytest.mark.parametrize("untested", [None, [["plate", "bolt"]]])
def test_an_overlap_that_was_not_tested_again_is_not_solved(untested):
    later = made(status="not_checked", untested=untested, checks=[OTHER_BAD])
    assert any("fails now" in reason for reason in versions.worse(made(clashes=[CLASH], checks=[OTHER]), later))
    assert "not tested again" in versions.worse(made(clashes=[CLASH]), made(status="not_checked", untested=untested))[0]


def test_an_overlap_is_solved_or_new_only_when_both_versions_were_tested():
    others = [["bolt", "width"]]  # this pair was left out, not the one that overlapped
    assert versions.worse(made(clashes=[CLASH], checks=[OTHER]), made(status="not_checked", untested=others, checks=[OTHER_BAD])) == []
    assert versions.worse(made(status="not_checked", untested=[["bolt", "plate"]]), made(clashes=[CLASH])) == []
    assert versions.worse(made(status="not_checked", untested=others), made(clashes=[CLASH])) == ["plate and bolt overlap now."]
    assert "2 pairs of parts" in versions.open_points(made(status="not_checked", untested=others + [["a", "b"]], checks=[GOOD]))[0]


def test_open_points_and_changed_rules_are_told():
    assert versions.open_points(made(checks=[GOOD])) == []
    assert "no checks" in versions.open_points(made())[0]
    assert len(versions.open_points(made(ok=False, checks=[BAD, ("mass", "not_checked", "x")], clashes=[("a", "b", False)],
                                         status="not_checked", calculations=[("beam", False)]))) == 6
    easier = made(checks=[("wall", "passed", "width >= 1")], clashes=[("plate", "bolt", True)])
    said = versions.verdict(made(checks=[GOOD]), easier)
    assert said["open"] == [] and "from width >= 3 to width >= 1" in said["notes"][0] and "marked as intended" in said["notes"][1]
    assert "was removed" in versions.notes(made(checks=[BAD]), made())[0]


# ---- a whole chat ------------------------------------------------------------
def size(value):
    return ("edit_design", {"operations": [{"op": "update_feature", "id": "box", "inputs": {"height": value}}]})


def fact(value, status="passed", ok=True):
    """The report of the design with this height."""
    row = {"id": "box", "name": "box", "type": "box", "status": "ok" if ok else "error"}
    return {"status": "done", "ok": ok, "parameters": {}, "features": [row], "bodies": {"box": {"size": value}}, "calculations": [],
            "checks": [{"id": "wall", "name": "Wall", "status": status, "expression": "size_z(box) > 3"}],
            "interference": {"status": "passed", "clashes": []}, "files": [{"name": "preview.glb"}], "changes": {}}


class Chat(Studio):
    """A chat about a box that is open as version 1 and passes its check."""

    def __init__(self, monkeypatch, turns, results):
        real = service.keep
        super().__init__(monkeypatch, turns, results)
        monkeypatch.setattr(service, "keep", real)
        monkeypatch.setattr(service, "current", self.current)
        self.job["base_number"] = 1
        self.base = {"number": 1, "model": rules.apply(rules.empty(), [add(BOX)]), "report": fact(10), "changes": None,
                     "files": {"preview.glb": "studio/p/old/preview.glb"}}
        self.shelf = {"studio/p/old/preview.glb": b"10"}

    async def current(self, project, number=None):
        return self.base

    async def cad(self, job, request, files=()):
        found = self.results.pop(0)
        height = str(request["model"]["features"][0]["inputs"]["height"]).encode()

        async def read(name): return height
        return found, read

    @property
    def answers(self):
        return [json.loads(m["content"]) for m in self.messages if m["role"] == "tool"]

    def height(self, revision):
        return revision["model"]["features"][0]["inputs"]["height"]


def end(text="Done"):
    return [("finish", {"message": text})]


async def test_a_worse_design_is_kept_but_does_not_take_the_place_of_the_good_one(monkeypatch):
    chat = Chat(monkeypatch, [[size(2)], end("Lower now"), end("Lower now, as you asked")], [fact(2, "failed")])
    await service.drive("j")
    assert "would be saved but not opened" in chat.answers[-1]["error"] and "Wall" in chat.answers[-1]["because"][0]
    saved = chat.finished["p_revision"]
    assert saved["open"] is False and chat.height(saved) == 2 and "Wall" in saved["verdict"]["why"][0]
    assert "not opened" in chat.finished["p_reply"] and "'Wall' fails now" in chat.finished["p_reply"]


async def test_the_assistant_is_told_when_it_was_better_before_and_can_go_back(monkeypatch):
    chat = Chat(monkeypatch, [[size(12)], [size(2)], [("restore_step", {"step": 99})], [("restore_step", {"step": 2})], end()],
                [fact(12), fact(2, "failed"), fact(12)])
    await service.drive("j")
    good, bad, wrong, back = chat.answers[:4]
    assert good["step"] == 2 and "worseThanStep" not in good and bad["worseThanStep"]["step"] == 2
    assert "Steps: 0, 2, 4" in wrong["error"] and back["checks"][0]["status"] == "passed"
    saved = chat.finished["p_revision"]
    assert saved["open"] and chat.height(saved) == 12 and "drafts" not in saved


async def test_a_request_that_stops_in_the_middle_opens_its_best_version(monkeypatch):
    monkeypatch.setattr(agent, "MAX_STEPS", 6)
    chat = Chat(monkeypatch, [[size(12)], [size(2)], [size(1)], end()], [fact(12), fact(2, "failed"), fact(1, "failed")])
    await service.drive("j")
    saved = chat.finished["p_revision"]
    assert saved["open"] and chat.height(saved) == 12 and [chat.height(d) for d in saved["drafts"]] == [1]
    assert "earlier one is open now" in chat.finished["p_reply"]


async def test_the_picture_of_a_saved_version_is_its_own(monkeypatch):
    """A later edit that fails used to write over the files of the version that was saved."""
    chat = Chat(monkeypatch, [[size(12)], [size(14)], [size(99)], *[end()] * 4], [fact(12), fact(14), fact(99, ok=False)])
    await service.drive("j")
    saved = chat.finished["p_revision"]
    assert chat.height(saved) == 14 and chat.shelf[saved["files"]["preview.glb"]] == b"14"
    failing, = saved["drafts"]
    assert chat.height(failing) == 99 and chat.shelf[failing["files"]["preview.glb"]] == b"99"
    assert len(chat.shelf) == 3  # with the old version; everything else of this chat was deleted


@pytest.mark.parametrize("seed", range(4))
async def test_random_chats_never_lose_or_spoil_a_version(monkeypatch, seed):
    """Random edits, returns, lost machines, storage faults and stops at any moment."""
    chance = random.Random(seed)
    for _ in range(60):
        heights = [chance.randint(11, 99) for _ in range(12)]
        status = {h: (chance.choice(("passed", "passed", "failed", "not_checked")), chance.random() > 0.2) for h in heights}
        chat = Chat(monkeypatch, [], [])

        async def turn(config, messages, tools, max_tokens):
            chat.messages = messages
            name, value = chance.choices([size(chance.choice(heights)), ("restore_step", {"step": chance.randint(0, 9)}), end()[0]], [6, 2, 1])[0]
            return {"calls": [{"id": "c", "name": name, "input": value}], "message": {"role": "assistant", "content": None}}

        async def cad(job, request, files=()):
            if chance.random() < 0.1:
                raise service.MachineLost("gone")
            height = request["model"]["features"][0]["inputs"]["height"]
            seen[height] = seen.get(height, 0) + 1

            async def read(name): return str(height).encode()
            return fact(height, *status.get(height, ("passed", True))), read
        store, seen = chat.storage, {}

        async def storage(path, method="GET", content=None, **more):
            if path.endswith("version.json") and chance.random() < 0.1:
                raise ConnectionError("storage is down")
            await store(path, method, content=content, **more)
        monkeypatch.setattr(models, "turn", turn)
        monkeypatch.setattr(service, "run_cad", cad)
        monkeypatch.setattr(db, "storage", storage)
        monkeypatch.setattr(agent, "MAX_STEPS", chance.randint(3, 30))
        stop = chance.randint(1, 40)
        for number in range(200):
            if number == stop and chat.job["state"].get("saved"):  # the Stop button
                row = json.loads(json.dumps(chat.job))
                await service.finish(row, "w", service.stopped(row, "You stopped this request."))
            if chat.finished or await service.advance("j", "w") == "done":
                break
        assert chat.finished, "the chat must end"
        revision = chat.finished["p_revision"]
        saved = [] if not revision else [*([revision] if "model" in revision else []), *revision.get("drafts", [])]
        for item in saved:
            assert chat.shelf[item["files"]["preview.glb"]] == str(chat.height(item)).encode(), "every version has its own picture"
        if revision and "model" in revision and revision["open"]:
            assert revision["report"]["ok"] and not versions.worse(versions.facts(chat.base["report"]), versions.facts(revision["report"]))
        if any(ok for h, (_, ok) in status.items() if h in seen):
            assert revision and any(item["report"]["ok"] for item in saved), "a working version is always kept"
        assert set(chat.shelf) == {"studio/p/old/preview.glb"} | {path for item in saved for path in item["files"].values()}
