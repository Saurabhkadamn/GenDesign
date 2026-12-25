"""The feature tree: every feature type, saved references, cache, rules and comparison."""
import json
import math
from pathlib import Path
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feature_catalog  # noqa: E402
import studio  # noqa: E402
from feature_engine import Engine, volume  # noqa: E402
from topology import select  # noqa: E402


def f(fid, kind, **inputs):
    return {"id": fid, "type": kind, "inputs": inputs}


def design(*features, **more):
    return {"features": list(features), "parameters": [], **more}


def build(*features, files=None, cache=None, **more):
    return Engine(design(*features, **more), files=files, cache=cache).rebuild()


def size(engine, body=None):
    bad = [r for r in engine.report if r["status"] == "error"]
    assert not bad, bad
    return volume(engine.bodies[body or next(iter(engine.bodies))].shape)


def message(engine, fid):
    return next(r for r in engine.report if r["id"] == fid)["message"]


PLATE = f("plate", "box", length=100, width=60, height=10)


def test_the_api_has_the_same_catalog():
    shipped = Path(__file__).resolve().parents[3] / "apps/api/forma_api/studio/feature_catalog.json"
    assert json.loads(shipped.read_text(encoding="utf-8")) == json.loads(json.dumps(feature_catalog.catalog()))


SIMPLE = {
    "revolve": ([f("s", "sketch", plane="XZ", profiles=[{"kind": "rectangle", "x": 15, "y": 5, "width": 10, "height": 10}]),
                 f("x", "revolve", sketch="s")], math.pi * (20**2 - 10**2) * 10),
    "sweep": ([f("s", "sketch", profiles=[{"kind": "circle", "diameter": 10}]),
               f("x", "sweep", sketch="s", path=[[0, 0, 0], [0, 0, 50]])], math.pi * 25 * 50),
    "loft": ([f("a", "sketch", profiles=[{"kind": "rectangle", "width": 20, "height": 20}]),
              f("b", "sketch", offset=30, profiles=[{"kind": "rectangle", "width": 10, "height": 10}]),
              f("x", "loft", sketches=["a", "b"], ruled=True)], 30 / 3 * (400 + 100 + 200)),
    "taper": ([f("s", "sketch", profiles=[{"kind": "rectangle", "width": 20, "height": 20}]),
               f("x", "extrude", sketch="s", distance=10, taper=10)], None),
    "sphere": ([f("x", "sphere", diameter=20)], 4 / 3 * math.pi * 1000),
    "torus": ([f("x", "torus", diameter=40, section=4)], 2 * math.pi**2 * 20 * 4),
    "cone": ([f("x", "cylinder", diameter=20, top_diameter=10, height=12)], math.pi * 12 / 3 * (100 + 25 + 50)),
    "tube": ([f("x", "cylinder", diameter=20, inner_diameter=10, height=12)], math.pi * 12 * 75),
    "slot": ([f("s", "sketch", profiles=[{"kind": "slot", "length": 30, "width": 10}]), f("x", "extrude", sketch="s", distance=2)],
             2 * (20 * 10 + math.pi * 25)),
    "hexagon": ([f("s", "sketch", profiles=[{"kind": "polygon", "diameter": 20, "sides": 6}]), f("x", "extrude", sketch="s", distance=1)],
                1.5 * math.sqrt(3) * 100),
    "ring sketch": ([f("s", "sketch", profiles=[{"kind": "circle", "diameter": 20}, {"kind": "circle", "diameter": 10}]),
                     f("x", "extrude", sketch="s", distance=1)], math.pi * 75),
    "bent sheet": ([f("x", "bent_sheet", segments=[{"length": 40, "bend": 90}, {"length": 30}], thickness=2, inside_radius=3, width=50)],
                   50 * 2 * (35 + 25) + 50 * math.pi / 4 * (25 - 9)),
    "code": ([f("x", "code", source="def build(p, body):\n    return cq.Workplane().box(p['a'], 10, 10)\n")], 2000),
}


@pytest.mark.parametrize("name", SIMPLE)
def test_solid_features_have_the_right_volume(name):
    features, expected = SIMPLE[name]
    engine = build(*features, parameters=[{"name": "a", "value": 20}])
    if expected is None:
        assert 0 < size(engine) != 4000
    else:
        assert size(engine) == pytest.approx(expected, rel=1e-5)


def test_machining_features():
    top = {"feature": "plate", "normal": "+Z"}
    engine = build(PLATE, f("holes", "hole", face=top, positions=[[-30, 0], [30, 0]], size="M8", style="counterbore", head_depth=4),
                   f("round", "fillet", edges=[{"feature": "plate", "parallel": "Z", "kind": "line"}], radius=8),
                   f("bevel", "chamfer", edges=[{"between": ["plate"], "extreme": "+Z", "kind": "line"}], distance=1))
    # sharp corners lose (4 - pi) r^2 in total
    before_bevel = 60000 - 2 * math.pi * (4.5**2 * 6 + 7.5**2 * 4) - (4 - math.pi) * 64 * 10
    assert 0.98 * before_bevel < size(engine) < before_bevel
    shell = build(f("b", "box", length=40, width=40, height=40), f("s", "shell", open_faces=[{"feature": "b", "normal": "+Z"}], thickness=2))
    assert size(shell) == pytest.approx(40**3 - 36 * 36 * 38, rel=1e-6)
    draft = build(f("b", "box", length=40, width=40, height=40),
                  f("d", "draft", faces=[{"feature": "b", "normal": "+X"}], angle=5, neutral_face={"feature": "b", "normal": "-Z"}))
    assert abs(size(draft) - 64000) == pytest.approx(40 * 40 * 40 * math.tan(math.radians(5)) / 2, rel=1e-4)


def test_patterns_and_mirror():
    pin = f("pin", "cylinder", diameter=6, height=5, position=[-40, -20, 10], body="plate")
    one = math.pi * 9 * 5
    row = build(PLATE, pin, f("row", "linear_pattern", features=["pin"], spacing=20, count=4, spacing2=20, count2=3))
    assert size(row) == pytest.approx(60000 + 12 * one, rel=1e-6)
    ring = build(PLATE, f("cut", "cylinder", diameter=6, height=20, position=[20, 0, -5], operation="cut"),
                 f("ring", "circular_pattern", features=["cut"], count=6))
    assert size(ring) == pytest.approx(60000 - 6 * math.pi * 9 * 10, rel=1e-6)
    assert size(build(PLATE, pin, f("m", "mirror", features=["pin"], plane="YZ"))) == pytest.approx(60000 + 2 * one, rel=1e-6)


def test_a_repeated_cut_says_when_copies_miss_the_body():
    slot = f("slot", "box", length=10, width=6, height=30, position=[-40, 30, -5], operation="cut")

    def words(**pattern):
        row = next(r for r in build(PLATE, slot, f("row", "linear_pattern", features=["slot"], **pattern)).report if r["id"] == "row")
        assert row["status"] == "ok"
        return " ".join(row.get("warnings", []))
    assert "3 of the 5 copies do not touch the body" in words(spacing=20, count=3, spacing2=60, direction2=[0, 1, 0], count2=2)
    assert words(spacing=20, count=3, spacing2=-60, direction2=[0, 1, 0], count2=2) == ""


def test_body_operations():
    other = f("rod", "cylinder", diameter=20, height=10, operation="new")
    cut = build(PLATE, other, f("c", "combine", body="plate", tools=["rod"], operation="cut"))
    assert list(cut.bodies) == ["plate"] and size(cut) == pytest.approx(60000 - 1000 * math.pi)
    kept = build(PLATE, other, f("c", "combine", body="plate", tools=["rod"], operation="intersect", keep_tools=True))
    assert set(kept.bodies) == {"plate", "rod"} and size(kept, "plate") == pytest.approx(1000 * math.pi)
    moved = build(PLATE, f("m", "move_body", body="plate", position=[0, 0, 50], rotation=[0, 0, 90], copy=True))
    assert len(moved.bodies) == 2
    box = moved.bodies["m"].shape.BoundingBox()
    assert (box.xlen, box.ylen, box.zmin) == pytest.approx((60, 100, 50), abs=1e-4)


def test_direct_edits_on_an_imported_part(tmp_path):
    part = cq.Workplane().box(60, 40, 10).faces(">Z").workplane().hole(8)
    cq.exporters.export(part, str(tmp_path / "old.step"))
    engine = build(f("old", "import", file="old.step"),
                   f("bigger", "resize_hole", faces=[{"feature": "old", "hole": True}], diameter=12),
                   f("thicker", "push_pull", face={"feature": "old", "normal": "+Z"}, distance=5), files=tmp_path)
    assert size(engine) == pytest.approx((60 * 40 - math.pi * 36) * 15, rel=1e-6)
    filled = build(f("old", "import", file="old.step"), f("no", "remove_faces", faces=[{"feature": "old", "hole": True}]), files=tmp_path)
    assert size(filled) == pytest.approx(24000, rel=1e-6)


def test_dxf_outline_becomes_a_part(tmp_path):
    import ezdxf
    document = ezdxf.new()
    document.header["$INSUNITS"] = 4
    space = document.modelspace()
    space.add_lwpolyline([(0, 0), (50, 0), (50, 30), (0, 30)], close=True)
    space.add_circle((25, 15), 5)
    document.saveas(tmp_path / "outline.dxf")
    engine = build(f("s", "sketch", profiles=[{"kind": "dxf", "file": "outline.dxf"}]), f("x", "extrude", sketch="s", distance=4), files=tmp_path)
    assert size(engine) == pytest.approx(4 * (1500 - 25 * math.pi), rel=1e-5)


def test_mistakes_are_explained_and_do_not_hide_the_rest():
    engine = build(PLATE, f("miss", "cylinder", diameter=5, height=5, position=[500, 0, 0], operation="cut"),
                   f("inside", "cylinder", diameter=5, height=5, body="plate"),
                   f("bad", "fillet", edges=[{"feature": "plate", "parallel": "Z", "kind": "line"}], radius=500),
                   f("ok", "cylinder", diameter=5, height=20, body="plate"))
    assert "does not touch" in message(engine, "miss") and "inside the body" in message(engine, "inside")
    assert [r["status"] for r in engine.report] == ["ok", "error", "error", "error", "ok"]


def test_every_saved_reference_finds_its_own_face_or_edge(tmp_path):
    model = design(PLATE, f("boss", "cylinder", diameter=20, height=30, body="plate"),
                   f("bore", "cylinder", diameter=8, height=50, position=[0, 0, -5], operation="cut"),
                   f("holes", "hole", face={"feature": "plate", "normal": "+Z"}, positions=[[-40, 20], [40, 20], [40, -20]], diameter=6),
                   f("wheel", "gear", module=2, teeth=17, width=8, bore=10, operation="new", position=[0, 100, 0]))
    engine = Engine(model).rebuild()
    studio.write_view(engine, studio.placed(engine), tmp_path)
    topology = json.loads((tmp_path / "topology.json").read_text())["bodies"]
    for name, body in engine.bodies.items():
        for target in ("face", "edge"):
            rows = topology[name][target + "s"]
            assert len(rows) == len(getattr(body, target + "s"))
            for index, row in enumerate(rows):
                assert select(body, row["ref"], target) == [index], (name, target, row["ref"])


def test_references_survive_a_change_of_size():
    def make(length):
        return build({**PLATE, "inputs": {**PLATE["inputs"], "length": length}},
                     f("h", "hole", face={"feature": "plate", "normal": "+Z"}, positions=[["length/2 - 10", 0]], diameter=6, origin="world"),
                     f("r", "fillet", edges=[{"feature": "h", "extreme": "+Z"}], radius=1), parameters=[{"name": "length", "value": length}])
    for length in (100, 140):
        assert all(r["status"] == "ok" for r in make(length).report), make(length).report


def run(tmp_path, monkeypatch, model, **request):
    root, output = tmp_path / "in", tmp_path / "out"
    root.mkdir(exist_ok=True)
    output.mkdir(exist_ok=True)
    monkeypatch.setenv("FORMA_CACHE_DIR", str(tmp_path / "cache"))
    (root / "studio.json").write_text(json.dumps({"action": "evaluate", "model": model, "cacheScope": "a1", **request}))
    studio.execute(root, output)
    return json.loads((output / "studio-result.json").read_text())


def machine(gap=1.0, height=10):
    return design({**PLATE, "inputs": {"length": 100, "width": 60, "height": "h"}}, f("pin", "cylinder", diameter=10, height=20, position=[0, 0, f"h + {gap}"], operation="new"),
                  parameters=[{"name": "h", "value": height}], bodies=[{"id": "plate", "material": "steel_s235"}, {"id": "pin", "material": "pom"}],
                  instances=[{"id": "base", "body": "plate"}, {"id": "p1", "body": "pin"}, {"id": "p2", "body": "pin", "position": [30, 0, 0]}],
                  checks=[{"id": "space", "expression": "gap(p1, base) >= 0.5"}, {"id": "low", "name": "Low", "expression": "size_z(plate) < 15"},
                          {"id": "weight", "expression": "mass() < 1"}, {"id": "typo", "expression": "gap(p1, nobody) > 0"}])


def test_report_cache_and_comparison(tmp_path, monkeypatch):
    first = run(tmp_path, monkeypatch, machine())
    assert first["ok"] and [c["status"] for c in first["checks"]] == ["passed", "passed", "passed", "not_checked"]
    assert next(b for b in first["bom"] if b["body"] == "pin")["quantity"] == 2
    assert first["totalMassKg"] == pytest.approx(60000e-9 * 7850 + 2 * 500 * math.pi * 1e-9 * 1410)
    second = run(tmp_path, monkeypatch, machine(height=20), before=first)
    assert [f_["cached"] for f_ in second["features"]] == [False, False]  # both depend on h
    assert [p["id"] for p in second["changes"]["newProblems"]] == ["low"]
    assert {b["id"] for b in second["changes"]["bodies"]} == {"plate", "pin"}
    again = run(tmp_path, monkeypatch, machine(), before=second)
    assert all(f_["cached"] for f_ in again["features"]) and again["bodies"]["pin"]["volumeMm3"] == pytest.approx(500 * math.pi)
    assert len(list((tmp_path / "cache/a1/view").glob("*.npz"))) == 4


def test_pairs_without_an_answer_are_named_and_the_others_are_still_tested(monkeypatch):
    items = [{"id": n, "name": n, "shape": cq.Solid.makeBox(10, 10, 10, cq.Vector(x, 0, 0))} for n, x in (("c", 0), ("b", 6), ("a", 12), ("far", 90))]
    late = studio.interference(items, seconds=-1)
    assert late["status"] == "not_checked" and late["untested"] == [["b", "c"], ["a", "b"]] and "time" in late["message"]
    real, calls = studio.volume, []

    def breaks_once(shape):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("kernel")
        return real(shape)
    monkeypatch.setattr(studio, "volume", breaks_once)
    result = studio.interference(items)
    assert result["status"] == "not_checked" and result["untested"] == [["b", "c"]] and "failed on b and c" in result["message"]
    assert [(c["a"], c["b"]) for c in result["clashes"]] == [("b", "a")] and result["pairsTested"] == 1


def test_clash_is_found_and_can_be_intended(tmp_path, monkeypatch):
    model = machine(gap=-3)
    result = run(tmp_path, monkeypatch, model)
    assert result["interference"]["status"] == "failed" and len(result["interference"]["clashes"]) == 2
    assert result["interference"]["clashes"][0]["volumeMm3"] == pytest.approx(75 * math.pi, rel=1e-5)
    model["allowedOverlaps"] = [["p1", "base"], ["base", "p2"]]
    assert run(tmp_path, monkeypatch, model)["interference"]["status"] == "passed"


def test_one_unsuitable_format_does_not_cancel_the_others(tmp_path, monkeypatch):
    plain_box = design(f("plate", "box", length=30, width=20, height=5))
    result = run(tmp_path, monkeypatch, plain_box, action="export", formats=["step", "flat_dxf", "stl"], name="plate")
    assert result["status"] == "done", result
    assert [(e["format"], e["name"], e["ok"]) for e in result["exports"]] == [
        ("step", "plate.step", True), ("flat_dxf", None, False), ("stl", "plate.stl", True)]
    assert "no bent sheet" in result["exports"][1]["note"]
    assert {x["name"] for x in result["files"]} == {"plate.step", "plate.stl"}
    alone = run(tmp_path, monkeypatch, plain_box, action="export", formats=["flat_dxf"], name="plate")
    assert alone["status"] == "failed" and "no bent sheet" in alone["message"]


def test_flat_pattern_export(tmp_path, monkeypatch):
    sheet = design(SIMPLE["bent sheet"][0][0])
    result = run(tmp_path, monkeypatch, sheet, action="export", formats=["flat_dxf", "step"], name="cover")
    assert result["status"] == "done" and all(e["ok"] for e in result["exports"])
    import ezdxf
    path = next((tmp_path / "out").glob("*flat*.dxf"))
    outline = next(iter(ezdxf.readfile(path).modelspace().query("LWPOLYLINE")))
    length = max(p[0] for p in outline.get_points())
    assert length == pytest.approx(35 + 25 + math.pi / 2 * (3 + 0.44 * 2), abs=1e-3)  # K-factor formula


def test_calculations_run_line_by_line_and_rules_can_use_them(tmp_path, monkeypatch):
    model = machine()
    model["calculations"] = [{"id": "bolt", "title": "Bolt stress", "lines": [
        {"name": "area", "expression": "pi/4 * 8**2", "unit": "mm2"}, {"name": "stress", "expression": "5000/area", "unit": "MPa"},
        {"name": "height", "expression": "size_z(plate) + h", "unit": "mm"}]},
        {"id": "bad", "title": "Bad", "lines": [{"name": "h", "expression": "1"}, {"name": "x", "expression": "nothing + 1"}]}]
    model["checks"] = [{"id": "ok", "expression": "calc(bolt, stress) < 100"}, {"id": "none", "expression": "calc(bolt, nope) < 1"}]
    first = run(tmp_path, monkeypatch, model)
    good, bad = first["calculations"]
    assert good["ok"] and [r["value"] for r in good["lines"]] == pytest.approx([math.pi * 16, 5000 / (math.pi * 16), 20])
    assert not bad["ok"] and "already in use" in bad["lines"][0]["message"] and "nothing" in bad["lines"][1]["message"]
    assert [c["status"] for c in first["checks"]] == ["passed", "not_checked"]
    model["parameters"][0]["value"] = 15
    changed = run(tmp_path, monkeypatch, model, before=first)["changes"]["calculations"]
    assert [(c["name"], c["before"], c["after"]) for c in changed] == [("height", pytest.approx(20), pytest.approx(30))]


def drawn(length):
    face = {"feature": "bolt_hole", "kind": "cylinder", "expect": 1}
    side = {"feature": "plate", "normal": "+X", "expect": 1}
    return design(f("plate", "box", length="length", width=60, height=10),
                  f("bolt_hole", "hole", face={"feature": "plate", "normal": "+Z"}, positions=[["length/2 - 10", 0]], diameter=6, origin="world"),
                  f("lid", "box", length=20, width=20, height=5, position=[0, 0, 40], operation="new"),
                  parameters=[{"name": "length", "value": length}],
                  bodies=[{"id": "plate", "name": "Base plate", "material": "steel_s235", "partNumber": "SV-001", "revision": "A"},
                          {"id": "lid", "material": "pom", "partNumber": "SV-002", "revision": "A"}],
                  instances=[{"id": "base", "body": "plate"}, {"id": "l1", "body": "lid"}, {"id": "l2", "body": "lid", "position": [30, 0, 0]}],
                  drawings=[{"id": "part", "componentId": "plate", "title": "Base plate", "autoDimensions": False,
                             "views": [{"id": "top", "kind": "top"}, {"id": "front", "kind": "front"}],
                             "dimensions": [{"id": "wide", "viewId": "front", "kind": "extent", "axis": "X"},
                                            {"id": "bore", "viewId": "top", "kind": "diameter", "reference": {"kind": "cylinder", "part": "plate", "ref": face}},
                                            {"id": "edge", "viewId": "top", "kind": "distance", "axis": "X", "offsetMm": 25,
                                             "reference": {"kind": "cylinder", "part": "plate", "ref": face},
                                             "secondReference": {"kind": "plane", "part": "plate", "ref": side}}]},
                            {"id": "all", "componentId": None, "title": "Assembly", "autoDimensions": False, "includeBom": True,
                             "views": [{"id": "iso", "kind": "isometric"}]}])


def test_drawings_follow_the_design_and_list_the_parts(tmp_path, monkeypatch):
    for length in (100, 160):
        result = run(tmp_path, monkeypatch, drawn(length), action="draw", name="Rig")
        assert result["status"] == "done", result
        assert [s["issues"] for s in result["sheets"]] == [[], []]
        assert result["sheets"][0]["dimensions"] == [f"front extent: {length}", "top diameter: Ø6", "top distance: 10"]
    names = {x["name"] for x in result["files"]}
    assert names == {"drawings.json", *(f"drawing-{s}.{e}" for s in ("part", "all") for e in ("svg", "pdf", "dxf"))}
    part, whole = json.loads((tmp_path / "out/drawings.json").read_text(encoding="utf-8"))["sheets"]
    words = " ".join(p["text"] for p in whole["primitives"] if p["type"] == "text")
    assert "SV-001" in words and "SV-002" in words
    hole = next(x for x in part["features"] if x["feature"] == "bolt_hole")
    assert hole["part"] == "plate" and hole["radiusMm"] == 3 and hole["ref"]["feature"] == "bolt_hole"
    moved = [x for x in whole["features"] if x["part"] == "l2" and x["kind"] == "plane"]
    assert len(moved) == 6 and max(x["center"][0] for x in moved) == pytest.approx(40)


def test_a_drawing_says_what_it_can_no_longer_find(tmp_path, monkeypatch):
    model = drawn(100)
    model["features"][1]["suppressed"] = True
    sheet = run(tmp_path, monkeypatch, model, action="draw")["sheets"][0]
    assert {i["id"] for i in sheet["issues"]} == {"bore", "edge"} and "choose again" in sheet["issues"][0]["message"].lower()
    model["drawings"][0]["componentId"] = "gone"
    assert "'gone'" in run(tmp_path, monkeypatch, model, action="draw")["message"]
