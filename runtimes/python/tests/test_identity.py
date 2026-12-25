"""A saved face or edge is found again after an edit, or reported as lost. It is never another one.

The truth in these tests is geometry worked out by hand (``where``). It never uses names, owners or history.
"""
import math
from pathlib import Path
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feature_engine import Engine  # noqa: E402
from topology import ReferenceError_, describe, select  # noqa: E402

UP = "+Z"


def f(fid, kind, keys=None, **inputs):
    return {"id": fid, "type": kind, "inputs": inputs, **({"keys": keys} if keys else {})}


def build(*features, files=None, cache=None, parameters=()):
    engine = Engine({"features": list(features), "parameters": list(parameters)}, files=files, cache=cache).rebuild()
    bad = [r for r in engine.report if r["status"] == "error"]
    assert not bad, bad
    return engine


def near(a, b):
    return math.dist(a, b) < 1e-3


def where(engine, target, body=None, **want):
    """Indexes of faces or edges with exactly this geometry."""
    item = engine.bodies[body or next(iter(engine.bodies))]
    rows = item.infos if target == "face" else [e[2] for e in item.edges]

    def same(info):
        for key, value in want.items():
            have = info.get(key)
            if have is None or (abs(have - value) > 1e-3 if isinstance(value, (int, float)) and not isinstance(value, bool)
                                else have != value if isinstance(value, (str, bool)) else not near(have, value)):
                return False
        return True
    return [i for i, info in enumerate(rows) if same(info)]


def save(engine, target, body=None, **want):
    """What a click stores: the reference of the one face or edge with this geometry."""
    found = where(engine, target, body, **want)
    assert len(found) == 1, (want, found)
    return describe(engine.bodies[body or next(iter(engine.bodies))], target, found[0])


def find(engine, target, ref, body=None):
    return select(engine.bodies[body or next(iter(engine.bodies))], ref, target)


PLATE = f("plate", "box", length=200, width=100, height=10)


def boss(name, x, height=20, **more):
    return f(name, "cylinder", diameter=30, height=height, position=[x, 0, 10], **more)


def circle(name, x, y=0, d=12):
    return {"kind": "circle", "id": name, "x": x, "y": y, "diameter": d}


def drilled(*circles, plate=PLATE, **more):
    return build(plate, f("s", "sketch", profiles=list(circles)),
                 f("holes", "extrude", sketch="s", through_all=True, operation="cut"), **more)


def test_equal_height_faces_are_never_mixed_up():
    before = build(PLATE, boss("a", -50), boss("b", 50))
    top_a, top_b = (save(before, "face", kind="plane", center=(x, 0, 30)) for x in (-50, 50))
    trim = f("trim", "box", length=60, width=60, height=20, position=[-50, 0, 25], operation="cut")
    after = build(PLATE, boss("a", -50), boss("b", 50), trim)
    with pytest.raises(ReferenceError_):
        find(after, "face", top_a)
    assert find(after, "face", top_b) == where(after, "face", kind="plane", center=(50, 0, 30))
    # A reference written by hand means the face this feature really made.
    assert find(before, "face", {"feature": "b", "normal": UP}) == where(before, "face", kind="plane", center=(50, 0, 30))


def test_shapes_of_one_sketch_keep_their_own_identity():
    before = drilled(circle("p", -50), circle("q", 50))
    wall_p, wall_q = (save(before, "face", kind="cylinder", center=(x, 0, 5)) for x in (-50, 50))
    rim_q = save(before, "edge", kind="circle", center=(50, 0, 10))
    # p is deleted and a new circle is drawn elsewhere; q moves.
    after = drilled(circle("q", 60), circle("r", 0))
    with pytest.raises(ReferenceError_):
        find(after, "face", wall_p)
    assert find(after, "face", wall_q) == where(after, "face", kind="cylinder", center=(60, 0, 5))
    assert find(after, "edge", rim_q) == where(after, "edge", kind="circle", center=(60, 0, 10))


def test_holes_of_one_feature_keep_their_own_identity():
    def holes(ids, positions):
        return build(PLATE, f("h", "hole", keys={"positions": {"ids": ids, "next": 9}}, diameter=8, positions=positions,
                              face={"feature": "plate", "normal": UP}, origin="world"))
    before = holes([1, 2, 3], [[-60, 0], [0, 0], [60, 0]])
    first, second, third = (save(before, "face", kind="cylinder", center=(x, 0, 5)) for x in (-60, 0, 60))
    after = holes([2, 3, 4], [[0, 20], [60, 0], [-60, 0]])  # 1 is deleted, 2 moves, 4 is new and stands where 1 was
    with pytest.raises(ReferenceError_):
        find(after, "face", first)
    assert find(after, "face", second) == where(after, "face", kind="cylinder", center=(0, 20, 5))
    assert find(after, "face", third) == where(after, "face", kind="cylinder", center=(60, 0, 5))


@pytest.mark.parametrize("kind", ["linear", "circular"])
def test_copies_keep_their_number_when_the_count_changes(kind):
    def row(count):
        pin = f("pin", "cylinder", diameter=6, height=5, position=[-80 if kind == "linear" else 40, 0, 10])
        many = (f("row", "linear_pattern", features=["pin"], spacing=20, count=count) if kind == "linear"
                else f("row", "circular_pattern", features=["pin"], angle=30 * (count - 1), count=count))
        return build(PLATE, pin, many)

    def top(number):
        if kind == "linear":
            return (-80 + 20 * number, 0, 15)
        return (40 * math.cos(math.radians(30 * number)), 40 * math.sin(math.radians(30 * number)), 15)
    before, longer, shorter = row(5), row(7), row(3)
    refs = [save(before, "face", kind="plane", center=top(n)) for n in range(5)]
    for number, ref in enumerate(refs):
        assert find(longer, "face", ref) == where(longer, "face", kind="plane", center=top(number))
        if number < 3:
            assert find(shorter, "face", ref) == where(shorter, "face", kind="plane", center=top(number))
        else:
            with pytest.raises(ReferenceError_):
                find(shorter, "face", ref)


def test_a_position_never_selects_something_far_away():
    engine = build(PLATE, f("cut", "box", length=60, width=60, height=30, position=[100, 50, -5], operation="cut"))
    gone = {"kind": "line", "parallel": "Z", "at": [100, 50, 5], "expect": 1}  # the corner that was cut away
    with pytest.raises(ReferenceError_):
        find(engine, "edge", gone)
    there = {"kind": "line", "parallel": "Z", "at": [-100, -50, 5], "expect": 1}
    assert find(engine, "edge", there) == where(engine, "edge", kind="line", center=(-100, -50, 5))
    anywhere_on_it = {"at": [-60, 20, 10], "expect": 1}
    assert find(engine, "face", anywhere_on_it) == where(engine, "face", kind="plane", normal=(0, 0, 1))


def steps(size):
    """One part that uses most ways to make and change a face."""
    return [f("b", "box", length=size, width=60, height=30),
            f("round", "fillet", edges=[{"feature": "b", "parallel": "Z", "kind": "line"}], radius=6),
            f("hollow", "shell", open_faces=[{"feature": "b", "normal": UP}], thickness=3),
            f("pull", "push_pull", face={"feature": "b", "normal": "-Z"}, distance=4),
            f("bore", "cylinder", diameter=10, height=60, position=[0, 0, -20], operation="cut"),
            f("wider", "resize_hole", faces=[{"feature": "bore", "hole": True}], diameter=14),
            f("bevel", "chamfer", edges=[{"feature": "wider", "extreme": "-Z", "kind": "circle"}], distance=1)]


def test_identity_goes_through_every_kind_of_change():
    before, after = build(*steps(100)), build(*steps(130))
    for find_, was, now in (
            ("face", dict(kind="plane", center=(50, 0, 13)), dict(kind="plane", center=(65, 0, 13))),   # outside wall
            ("face", dict(kind="cylinder", radius=7), dict(kind="cylinder", radius=7)),                 # resized hole
            ("face", dict(kind="plane", normal=(0, 0, -1)), dict(kind="plane", normal=(0, 0, -1))),     # pulled bottom
            ("face", dict(kind="cone"), dict(kind="cone"))):                                            # bevel
        if was.get("center"):  # the pull merges its sides with the wall, so the middle is lower
            was = {"kind": "plane", "normal": (1, 0, 0), "box": None}
            found = [i for i, x in enumerate(before.bodies["b"].infos) if x["kind"] == "plane" and near(x["normal"], (1, 0, 0)) and x["center"][0] > 49]
            truth = [i for i, x in enumerate(after.bodies["b"].infos) if x["kind"] == "plane" and near(x["normal"], (1, 0, 0)) and x["center"][0] > 64]
        else:
            found, truth = where(before, find_, **was), where(after, find_, **now)
        assert len(found) == len(truth) == 1
        assert find(after, find_, describe(before.bodies["b"], find_, found[0])) == truth
    # Four round corners outside and four inside: every one goes to the same corner.
    for index, info in enumerate(before.bodies["b"].infos):
        if info["kind"] == "cylinder" and info["radius"] != 7:
            corner = [math.copysign(1, v) for v in info["center"][:2]]
            hit = find(after, "face", describe(before.bodies["b"], "face", index))
            assert len(hit) == 1
            new = after.bodies["b"].infos[hit[0]]
            assert new["radius"] == pytest.approx(info["radius"]) and [math.copysign(1, v) for v in new["center"][:2]] == corner


def test_every_face_has_an_identity_and_the_cache_keeps_it(tmp_path):
    first, second = build(*steps(100), cache=tmp_path), build(*steps(100), cache=tmp_path)
    assert all(r["cached"] for r in second.report)
    for target in ("face", "edge"):
        count = len(getattr(first.bodies["b"], target + "s"))
        refs = [describe(first.bodies["b"], target, i) for i in range(count)]
        assert [find(second, target, r) for r in refs] == [[i] for i in range(count)]
        # Size changes are ordinary; a reference that needs an exact position would be lost by each of them.
        assert not [r for r in refs if "at" in r]


def test_an_inserted_cut_splits_an_edge_and_both_pieces_stay():
    before = build(PLATE)
    edge = save(before, "edge", kind="line", center=(0, 50, 10))
    after = build(PLATE, f("slot", "box", length=20, width=20, height=30, position=[0, 50, -5], operation="cut"))
    pieces = [i for i, (_, _, x) in enumerate(after.bodies["plate"].edges)
              if x["kind"] == "line" and near(x["center"][1:], (50, 10)) and abs(x["direction"][0]) > .9]
    assert len(pieces) == 2 and sorted(find(after, "edge", edge)) == sorted(pieces)


def test_one_piece_of_a_split_face_is_found_or_lost_but_not_swapped():
    slot = f("slot", "box", length=20, width=200, height=5, position=[0, 0, 8], operation="cut")
    before = build(PLATE, slot)
    left = save(before, "face", kind="plane", center=(-55, 0, 10))
    longer = build({**PLATE, "inputs": {**PLATE["inputs"], "length": 260}}, slot)
    assert find(longer, "face", left) == where(longer, "face", kind="plane", center=(-70, 0, 10))
    cut_off = build(PLATE, slot, f("off", "box", length=100, width=200, height=40, position=[-60, 0, -5], operation="cut"))
    with pytest.raises(ReferenceError_):
        find(cut_off, "face", left)


def test_an_imported_part_keeps_its_faces(tmp_path):
    part = cq.Workplane().box(60, 40, 10).faces(">Z").workplane().rect(40, 20, forConstruction=True).vertices().hole(6)
    cq.exporters.export(part, str(tmp_path / "old.step"))
    bring = f("old", "import", file="old.step")
    before = build(bring, files=tmp_path)
    refs = {(x, y): save(before, "face", kind="cylinder", center=(x, y, 0)) for x in (-20, 20) for y in (-10, 10)}
    side = save(before, "face", kind="plane", normal=(1, 0, 0))
    after = build(bring, f("cut", "box", length=20, width=20, height=30, position=[-20, 10, -15], operation="cut"),
                  f("thick", "push_pull", face={"feature": "old", "normal": UP}, distance=5), files=tmp_path)
    for (x, y), ref in refs.items():
        if (x, y) == (-20, 10):
            with pytest.raises(ReferenceError_):
                find(after, "face", ref)
        else:
            hit = find(after, "face", ref)
            assert hit and all(near(after.bodies["old"].infos[i]["center"][:2], (x, y)) for i in hit)
    assert find(after, "face", side) == where(after, "face", kind="plane", normal=(1, 0, 0))
    # Another file under the same name is another part: nothing is carried over by number.
    cq.exporters.export(cq.Workplane().box(60, 40, 10).faces(">Z").workplane().hole(6), str(tmp_path / "old.step"))
    replaced = build(bring, files=tmp_path)
    with pytest.raises(ReferenceError_):
        find(replaced, "face", refs[(20, 10)])


def test_mirrors_copies_and_joined_bodies():
    pin = f("pin", "cylinder", diameter=10, height=15, position=[60, 30, 10])
    engine = build(PLATE, pin, f("m", "mirror", features=["pin"], plane="YZ"))
    left, right = (save(engine, "face", kind="plane", center=(x, 30, 25)) for x in (-60, 60))
    moved = build(PLATE, {**pin, "inputs": {**pin["inputs"], "position": [40, 30, 10]}}, f("m", "mirror", features=["pin"], plane="YZ"))
    assert find(moved, "face", left) == where(moved, "face", kind="plane", center=(-40, 30, 25))
    assert find(moved, "face", right) == where(moved, "face", kind="plane", center=(40, 30, 25))
    rod = f("rod", "cylinder", diameter=20, height=40, operation="new")
    both = build(PLATE, rod, f("c", "combine", body="plate", tools=["rod"], operation="join"))
    alone = build(PLATE, rod)
    top = save(alone, "face", body="rod", kind="plane", center=(0, 0, 40))
    assert find(both, "face", top) == where(both, "face", kind="plane", center=(0, 0, 40))
    copy = build(PLATE, f("up", "move_body", body="plate", position=[0, 0, 50], copy=True))
    ours, theirs = (describe(copy.bodies[b], "face", 0) for b in ("plate", "up"))
    with pytest.raises(ReferenceError_):
        find(copy, "face", ours, body="up")
    assert find(copy, "face", theirs, body="up") == [0]


def test_custom_code_faces_are_found_only_while_they_are_the_same():
    def made(size):
        return build(f("c", "code", source=f"def build(p, body):\n    return cq.Workplane().box({size}, 10, 10)\n"))
    ref = save(made(20), "face", kind="plane", normal=(1, 0, 0))
    assert find(made(20), "face", ref) == where(made(20), "face", kind="plane", normal=(1, 0, 0))
    with pytest.raises(ReferenceError_):
        find(made(30), "face", ref)


@pytest.mark.parametrize("change", ["taper", "partial turn", "sweep", "loft", "gear", "bent sheet"])
def test_made_solids_keep_their_faces_when_a_size_changes(change):
    square = [{"kind": "rectangle", "id": "r", "x": 30, "width": 20, "height": 12}, {"kind": "circle", "id": "c", "x": 30, "diameter": 5}]

    def make(k):
        if change == "taper":
            return [f("s", "sketch", profiles=square[:1]), f("x", "extrude", sketch="s", distance=10 * k, taper=5)]
        if change == "partial turn":
            return [f("s", "sketch", plane="XZ", profiles=square), f("x", "revolve", sketch="s", angle=90 * k)]
        if change == "sweep":
            return [f("s", "sketch", profiles=[{**p, "x": 0} for p in square[:1]]),
                    f("x", "sweep", sketch="s", path=[[0, 0, 0], [0, 0, 50 * k], [60, 0, 50 * k]])]
        if change == "loft":
            return [f("s", "sketch", profiles=square[:1]), f("t", "sketch", offset=30 * k, profiles=[{**square[0], "width": 10}]),
                    f("x", "loft", sketches=["s", "t"], ruled=True)]
        if change == "gear":
            return [f("x", "gear", module=2, teeth=17, width=8 * k, bore=10)]
        return [f("x", "bent_sheet", segments=[{"length": 40 * k, "bend": 90}, {"length": 30, "bend": -45}, {"length": 20}],
                  thickness=2, inside_radius=3, width=50)]
    a, b = build(*make(1)).bodies["x"], build(*make(1.2)).bodies["x"]
    assert len(a.faces) == len(b.faces)
    hits = [select(b, describe(a, "face", i), "face") for i in range(len(a.faces))]
    # Same recipe, same order: the kernel builds both solids alike, so equal numbers are the same face.
    assert hits == [[i] for i in range(len(a.faces))]


def test_a_point_beside_the_face_is_refused_and_the_message_says_where_the_face_is():
    """A saved design pointed 19 mm beside the face. The nearest face was then drilled without a word."""
    body = build(f("b", "box", length=40, width=40, height=80)).bodies["b"]
    with pytest.raises(ReferenceError_, match=r"closest face that fits the rest is 19 mm away, at \[0\.0, 0\.0, 80\.0\]"):
        select(body, {"feature": "b", "normal": UP, "at": [0, 0, 61]}, "face")
