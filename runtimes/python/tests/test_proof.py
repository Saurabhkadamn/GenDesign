"""A broken solid is never reported as good. Its volume, weight and strength would be random numbers."""
from pathlib import Path
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feature_engine  # noqa: E402
from feature_engine import Engine  # noqa: E402


def code(body, operation="new", **more):
    return {"id": "c", "type": "code", "inputs": {"operation": operation, "source": f"import cadquery as cq\ndef build(p, body):\n    {body}", **more}}


BLOCK = {"id": "b", "type": "box", "inputs": {"length": 60, "width": 60, "height": 3}}
CROSSED = "return cq.Workplane().polyline([(0,0),(30,0),(30,20),(10,20),(10,-10),(0,-10)]).close().extrude(5).val()"
OPEN = "return cq.Solid(cq.Compound.makeCompound(cq.Solid.makeBox(9,9,9).Faces()[:5]).wrapped)"
GOOD = "return cq.Workplane().polyline([(0,0),(30,0),(30,20),(10,20)]).close().extrude(5).val()"


@pytest.mark.parametrize("before,operation", [((), "new"), ((BLOCK,), "join"), ((BLOCK,), "cut")])
def test_a_shape_that_cuts_through_itself_is_refused_even_when_the_kernel_repairs_it(before, operation):
    engine = Engine({"features": [*before, code(CROSSED, operation)]}).rebuild()
    assert engine.report[-1]["status"] == "error" and "cuts through itself" in engine.report[-1]["message"]
    assert "c" not in engine.bodies


def test_a_new_body_that_stays_broken_after_repair_is_refused(monkeypatch):
    """The welded frame of the hard test: 35 tubes made one solid that the kernel itself calls broken."""
    monkeypatch.setattr(feature_engine, "heal", lambda shape: shape)
    monkeypatch.setattr(feature_engine, "tidy", lambda shape: (shape, None))
    engine = Engine({"features": [code(CROSSED)]}).rebuild()
    assert engine.report[-1]["status"] == "error" and "broken" in engine.report[-1]["message"] and not engine.bodies


def test_a_good_custom_shape_is_accepted_without_the_slow_check(monkeypatch):
    monkeypatch.setattr(feature_engine, "cuts_itself", lambda shape: pytest.fail("only a repaired shape needs it"))
    engine = Engine({"features": [code(GOOD)]}).rebuild()
    assert engine.report[-1]["status"] == "ok" and engine.bodies["c"].shape.isValid()


def test_a_broken_solid_in_a_supplier_file_is_kept_with_a_warning(tmp_path, monkeypatch):
    """Nobody here can redesign a bought part, so it stays, but nobody is told that it is fine."""
    import interop
    cq.exporters.export(cq.Workplane().box(10, 10, 10), str(tmp_path / "part.step"))
    crossed = cq.Workplane().polyline([(0, 0), (30, 0), (30, 20), (10, 20), (10, -10), (0, -10)]).close().extrude(5).val()
    monkeypatch.setattr(interop, "load_shape", lambda path: (crossed, {}))
    engine = Engine({"features": [{"id": "p", "type": "import", "inputs": {"file": "part.step"}}]}, tmp_path).rebuild()
    assert engine.report[-1]["status"] == "ok" and any("cannot be trusted" in w for w in engine.report[-1]["warnings"])


# ---- proof after every step --------------------------------------------------
def f(id_, kind, **inputs):
    return {"id": id_, "type": kind, "inputs": inputs}


PLATE = f("p", "box", length=60, width=40, height=10, centered=False)


def drill(id_, x, y, d, z=-5, height=20, operation="cut"):
    return f(id_, "cylinder", diameter=d, height=height, position=[x, y, z], operation=operation)


def last(*features):
    engine = Engine({"features": list(features)}).rebuild()
    return engine.report[-1], engine


@pytest.mark.parametrize("features", [
    [drill("a", 20, 20, 10), drill("b", 30, 20, 10)],  # two holes that just touch
    [drill("a", 20, 5, 10)],  # a hole that just touches the side
    [drill("a", 30, 45, 10, z=0, height=10, operation="join")],  # a pin that touches the plate along one line
    [f("q", "box", length=10, width=10, height=10, centered=False, position=[60, 40, 0], operation="join")],
    [drill("a", 20, 20, 10, z=0.00001)]])  # a floor of a hundredth of a micrometre
def test_a_wall_without_thickness_is_refused(features):
    row, engine = last(PLATE, *features)
    assert row["status"] == "error" and "no thickness" in row["message"], row
    assert len(engine.bodies["p"].faces) in (6, 7)  # the body is as it was before this step


def test_a_paper_thin_wall_is_reported_with_its_size_and_place():
    row, _ = last(PLATE, drill("a", 20, 20, 10), drill("b", 30.02, 20, 10))
    assert row["status"] == "ok" and "0.02 mm" in row["warnings"][0] and "25.01" in row["warnings"][0]
    row, _ = last(PLATE, drill("a", 20, 20, 10), drill("b", 30.5, 20, 10))
    assert row["status"] == "ok" and "warnings" not in row


def test_a_supplier_part_with_a_zero_wall_is_kept_with_a_warning(tmp_path):
    shape = cq.Workplane().box(60, 40, 10).cut(cq.Workplane().center(-5, 0).circle(5).extrude(20, both=True)).cut(
        cq.Workplane().center(5, 0).circle(5).extrude(20, both=True))
    cq.exporters.export(shape, str(tmp_path / "part.step"))
    engine = Engine({"features": [f("p", "import", file="part.step")]}, tmp_path).rebuild()
    assert engine.report[-1]["status"] == "ok" and any("no thickness" in w for w in engine.report[-1]["warnings"])


TWO = [PLATE, f("saw", "box", length=10, width=60, height=30, centered=False, position=[25, -5, -5], operation="cut")]


def test_a_step_never_drops_a_separate_piece_of_a_body():
    for step in (f("h", "shell", thickness=1), f("r", "fillet", edges=[{"feature": "p", "parallel": "Z", "extreme": "-X"}], radius=2)):
        row, engine = last(*TWO, step)
        assert row["status"] == "error" and "several pieces" in row["message"], row
        assert len(engine.bodies["p"].shape.Solids()) == 2


def test_faces_that_do_not_meet_exactly_are_reported(monkeypatch):
    for size, status in ((0.02, "ok"), (0.5, "error")):
        monkeypatch.setattr(feature_engine, "looseness", lambda shape: size)
        row, _ = last(PLATE)
        assert row["status"] == status and str(size) in (row.get("message") or row["warnings"][0])


def test_the_size_of_a_change_is_checked_for_edges_and_slopes(monkeypatch):
    """The kernel could return a valid solid that is simply the wrong one."""
    edge = f("r", "fillet", edges=[{"feature": "p", "parallel": "Z", "extreme": "-X"}], radius=2)
    slope = f("d", "draft", neutral_face={"feature": "p", "normal": "-Z"}, faces=[{"feature": "p", "normal": "+X"}], angle=3)
    for step in (edge, slope):
        assert last(PLATE, step)[0]["status"] == "ok"
    real = feature_engine.BRepFilletAPI_MakeFillet

    class TooFar:
        def __init__(self, shape): self.maker = real(shape)
        def Add(self, radius, edge): self.maker.Add(16, edge)
        def __getattr__(self, name): return getattr(self.maker, name)
    monkeypatch.setattr(feature_engine, "BRepFilletAPI_MakeFillet", TooFar)
    monkeypatch.setattr(feature_engine.Trace, "changed", lambda self, history, shape: self._move(cq.Workplane().box(20, 20, 9).val(), []))
    for step in (edge, slope):
        row = last(PLATE, step)[0]
        assert row["status"] == "error" and "result is wrong" in row["message"], row


def test_loose_pieces_that_run_into_each_other_are_refused():
    """The volume they share would be weighed twice."""
    def tubes(gap):
        code = f"import cadquery as cq\ndef build(*_):\n    a = cq.Solid.makeCylinder(5, 50)\n    return cq.Compound.makeCompound([a, a.moved(cq.Location(cq.Vector({gap}, 0, 0)))])"
        return last(f("t", "code", source=code))
    row, _ = tubes(8)
    assert row["status"] == "error" and "counted twice" in row["message"], row
    row, engine = tubes(10.02)
    assert row["status"] == "ok" and len(engine.bodies["t"].shape.Solids()) == 2, row
    assert not any("mm apart" in w for w in row.get("warnings", []))
