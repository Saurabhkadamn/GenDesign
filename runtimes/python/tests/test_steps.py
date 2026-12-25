"""Saved steps: a new machine starts warm, and a missing or damaged file never changes a result."""
import json
from pathlib import Path
import random
import shutil
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import steps  # noqa: E402
import studio  # noqa: E402
from feature_engine import Engine, volume  # noqa: E402


def f(id_, kind, **inputs):
    return {"id": id_, "type": kind, "inputs": inputs}


def part(holes=8, width=60, last=2):
    """A plate with holes, a boss on a sketch, a pattern of a cut and a rounded edge."""
    return {"features": [
        f("plate", "box", length=160, width=width, height=10, centered=False),
        *(f(f"h{n}", "cylinder", diameter=5, height=20, position=[10 + 12 * n, 10, -5], operation="cut") for n in range(holes)),
        f("s", "sketch", offset=10, profiles=[{"kind": "rectangle", "id": "a", "x": 30, "y": 40, "width": 20, "height": 12}]),
        f("boss", "extrude", sketch="s", distance=8),
        f("slot", "box", length=4, width=6, height=30, position=[60, 40, 0], operation="cut"),
        f("row", "linear_pattern", features=["slot"], direction="+X", spacing=12, count=5),
        f("round", "fillet", edges=[{"feature": "plate", "parallel": "Z", "kind": "line"}], radius=last)]}


def facts(engine):
    assert all(row["status"] == "ok" for row in engine.report), engine.report
    return {name: (volume(b.shape), sorted(map(sorted, b.names)), b.owners and sorted(b.owners)) for name, b in engine.bodies.items()}


def same(a, b):
    assert set(a) == set(b)
    for name in a:
        assert a[name][0] == pytest.approx(b[name][0], rel=1e-9) and a[name][1:] == b[name][1:]


@pytest.fixture
def moved(tmp_path, monkeypatch):
    """Build on one machine, pack, and open the pack on an empty one. Returns the folder of the new machine."""
    monkeypatch.setattr(steps, "WORTH", 0)

    def go(model, apart=1e9):
        monkeypatch.setattr(steps, "APART", apart)
        first, second = tmp_path / "first", tmp_path / "second"
        for folder in (first, second):
            shutil.rmtree(folder, ignore_errors=True)
        engine = Engine(model, cache=first).rebuild()
        assert studio.pack_steps(engine, tmp_path / "steps.zip")
        steps.unpack(tmp_path / "steps.zip", second)
        return second
    return go


def test_an_unchanged_design_reads_one_shape(tmp_path, monkeypatch):
    first, reads, read = Engine(part(), cache=tmp_path).rebuild(), [], steps.read_brep
    monkeypatch.setattr(steps, "read_brep", lambda path: reads.append(path) or read(path))
    again = Engine(part(), cache=tmp_path).rebuild()
    same(facts(first), facts(again))
    assert len(reads) == 1 and all(row["cached"] for row in again.report)


def test_a_new_machine_opens_the_design_without_building_anything(moved):
    engine = Engine(part(), cache=moved(part())).rebuild()
    assert all(row["cached"] for row in engine.report)
    same(facts(engine), facts(Engine(part()).rebuild()))


@pytest.mark.parametrize("change", [dict(last=3), dict(holes=5), dict(width=70)])
def test_an_edit_on_a_new_machine_gives_exactly_the_same_part(moved, change):
    """The pack holds only the last shape, so steps before the edit are made again."""
    same(facts(Engine(part(**change), cache=moved(part())).rebuild()), facts(Engine(part(**change)).rebuild()))


def test_random_edits_and_random_damage_never_change_a_result(moved):
    chance = random.Random(7)
    for _ in range(8):
        folder = moved(part(), apart=chance.choice([0, 0.02, 1e9]))
        for path in [p for p in folder.rglob("*") if p.is_file()]:
            fate = chance.random()
            if fate < 0.1:
                path.unlink()
            elif fate < 0.2:
                path.write_bytes(path.read_bytes()[:chance.randrange(200)])
        model = part(chance.randint(2, 11), chance.choice([60, 75]), chance.choice([1, 2]))
        chosen = Engine(model, cache=folder).rebuild()
        same(facts(chosen), facts(Engine(model).rebuild()))
        same(facts(Engine(model, cache=folder).rebuild()), facts(chosen))  # and the repaired folder is good


def test_a_folder_that_cannot_be_written_only_makes_it_slower(moved, monkeypatch):
    folder = moved(part())
    monkeypatch.setattr(steps.Steps, "write", lambda *a: None)
    same(facts(Engine(part(last=3), cache=folder).rebuild()), facts(Engine(part(last=3)).rebuild()))


def test_the_pack_is_written_only_for_real_new_work(tmp_path, monkeypatch):
    engine = Engine(part(), cache=tmp_path / "c").rebuild()
    assert not studio.pack_steps(engine, tmp_path / "steps.zip")  # it was made in under three seconds
    monkeypatch.setattr(steps, "WORTH", 0.01)
    assert studio.pack_steps(engine, tmp_path / "steps.zip")
    assert not studio.pack_steps(engine, tmp_path / "steps.zip")  # nothing new since then
    monkeypatch.setattr(steps, "MOST_PACKED", 1000)
    monkeypatch.setattr(steps, "WORTH", 1e-9)
    engine = Engine(part(width=90), cache=tmp_path / "c").rebuild()
    assert not studio.pack_steps(engine, tmp_path / "big.zip") and not (tmp_path / "big.zip").exists()


@pytest.mark.parametrize("name", ["../out.json", "ab/../../out.json", "/out.json", "ab/abcdefabcdefabcdef/run.py", "ab/abcdefabcdefabcdef/record.json/x"])
def test_a_pack_cannot_write_anywhere_else(tmp_path, name):
    with zipfile.ZipFile(tmp_path / "steps.zip", "w") as out:
        out.writestr(name, "{}")
    steps.unpack(tmp_path / "steps.zip", tmp_path / "machine")
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "steps.zip"]


def test_a_pack_that_is_not_a_pack_is_ignored(tmp_path):
    (tmp_path / "steps.zip").write_bytes(b"PK\x03\x04 nothing")
    steps.unpack(tmp_path / "steps.zip", tmp_path / "machine")
    steps.unpack(tmp_path / "missing.zip", tmp_path / "machine")
    assert not (tmp_path / "machine/packed.json").exists()


def test_the_worker_gives_and_takes_the_pack(tmp_path, monkeypatch):
    monkeypatch.setattr(steps, "WORTH", 0)
    results = []
    for number, machine in enumerate(("one", "two")):
        root, output = tmp_path / machine, tmp_path / f"{machine}-out"
        (root / "uploads").mkdir(parents=True)
        output.mkdir()
        if number:
            shutil.copy(tmp_path / "one-out/steps.zip", root / "uploads/steps.zip")
        monkeypatch.setenv("FORMA_CACHE_DIR", str(tmp_path / f"{machine}-cache"))
        (root / "studio.json").write_text(json.dumps({"action": "evaluate", "model": part(), "cacheScope": "a1", "share": True}))
        studio.execute(root, output)
        results.append(json.loads((output / "studio-result.json").read_text()))
    first, second = results
    assert first["steps"] is True and second["steps"] is False and "steps.zip" not in [file["name"] for file in first["files"]]
    assert all(row["cached"] for row in second["features"])
    assert first["bodies"]["plate"]["volumeMm3"] == pytest.approx(second["bodies"]["plate"]["volumeMm3"], rel=1e-12)
    assert (tmp_path / "one-out/topology.json").read_bytes() == (tmp_path / "two-out/topology.json").read_bytes()
    changes = studio.compare(first, second)
    assert not any(changes[part_] for part_ in ("parameters", "features", "bodies", "checks", "calculations", "newProblems"))


def test_steps_missing_one_after_another_do_not_end_the_use_of_saved_steps(tmp_path):
    """Every change below needs another shape that was too quick to be worth saving."""
    folder = tmp_path / "c"
    model = part()
    Engine(model, cache=folder).rebuild()
    for file in folder.rglob("*.brep"):
        file.unlink()
    for width in (81, 82, 83):
        changed = part(width=width)
        engine = Engine(changed, cache=folder).rebuild()
        assert engine.steps
        same(facts(engine), facts(Engine(changed).rebuild()))
    engine = Engine(model, cache=folder).rebuild()
    assert engine.steps
    same(facts(engine), facts(Engine(model).rebuild()))


# ---- the whole request, as the server sends it -------------------------------
class Machine:
    """One computer in the cloud: its own cache, and only the files the server sends."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.monkeypatch, self.pack = folder, monkeypatch, None

    def run(self, model, pack=None, **request):
        self.monkeypatch.setenv("FORMA_CACHE_DIR", str(self.folder / "cache"))
        shutil.rmtree(self.folder / "job", ignore_errors=True)
        root, output = self.folder / "job", self.folder / "job/out"
        (root / "uploads").mkdir(parents=True)
        output.mkdir()
        if pack:
            (root / "uploads/steps.zip").write_bytes(pack)
        (root / "studio.json").write_text(json.dumps({"action": "evaluate", "model": model, "cacheScope": "abc", "share": True, **request}))
        studio.execute(root, output)
        self.pack = (output / "steps.zip").read_bytes() if (output / "steps.zip").exists() else None
        return json.loads((output / "studio-result.json").read_text())


def test_a_private_server_keeps_its_own_saved_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(steps, "WORTH", 0)
    machine = Machine(tmp_path, monkeypatch)
    assert "steps" not in machine.run(part(), share=False) and machine.pack is None


def test_a_design_that_needs_longer_than_one_run_is_finished_in_several(tmp_path, monkeypatch):
    """Every run stops between two steps, on another machine each time, and the result is that of one long run."""
    monkeypatch.setattr(steps, "WORTH", 0)
    whole, pack, seen = Machine(tmp_path / "whole", monkeypatch).run(part()), None, []
    for number in range(40):
        machine = Machine(tmp_path / str(number), monkeypatch)
        result = machine.run(part(), pack, seconds=1e-6)
        if result["status"] == "done":
            break
        assert result["status"] == "unfinished" and result["steps"] and result["files"] == []
        seen.append(result["done"])
        pack = machine.pack
    assert seen == [*range(1, len(whole["features"]) + 1)] and result["status"] == "done"
    assert studio.compare(whole, result) == studio.compare(whole, whole)
    for name, body in whole["bodies"].items():
        assert result["bodies"][name]["volumeMm3"] == pytest.approx(body["volumeMm3"], rel=1e-9)


def test_without_saved_steps_a_run_never_stops_itself(tmp_path):
    engine = Engine(part(), until=1e-9).rebuild()
    assert len(engine.report) == len(part()["features"])
