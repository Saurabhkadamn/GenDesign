"""Eight hard cases that the design record must carry before its format is frozen.

Each case is written down once, and then broken in the ways a hurried engineer or an AI would break it.
"""
from copy import deepcopy

import pytest

from forma_api.studio.model import EditError
from forma_api.studio.record import Design, grip, open_points, plan, recount

X, Z, ZERO = [1, 0, 0], [0, 0, 1], [0, 0, 0]


def record(**sections):
    base = {"schemaVersion": 2, "requirements": [{"id": "R1", "words": "It must run for 20,000 hours.", "source": "brief, page 2", "confirmed": True}],
            "loadcases": [{"id": "run", "name": "Normal running", "values": {"force": 4000, "speed": 1500}, "source": "brief, page 3", "confirmed": True}],
            "materials": [{"id": "steel", "name": "C45", "condition": "normalised", "values": {"yield": 305}, "source": "supplier sheet"}]}
    return {**base, **sections}


def part(name, kind="part", **more):
    return {"id": name, "kind": kind, "name": name, **({"features": [{"id": f"{name}_body", "type": "box", "inputs": {}}]} if kind == "part" else {}), **more}


def used(*names, **inside):
    return [{"id": n, "component": n, **({"in": inside[n]} if n in inside else {})} for n in names]


def member(name, role, at=None, station=None, change="cut", **more):
    return {"part": name, "role": role, "change": change, **({"at": at} if at else {}), **({"station": station} if station else {}), **more}


LOAD = {"from": "loadcase.run"}


def crankshaft():
    """Five split bearings on one axis. The bore is made after the caps are bolted on. One bearing holds the shaft along its axis."""
    names = [f"main{i}" for i in range(1, 6)]
    return record(
        components=[part("block"), part("cap"), part("shaft"), part("crankcase", "group", stages=[{"id": "bored", "after": ["cap_screws"]}])],
        occurrences=used("block", "cap", "shaft", block="crankcase", cap="crankcase"),
        skeleton={"axes": [{"id": "crank", "point": ZERO, "direction": X}, {"id": "screw", "point": [0, 40, 0], "direction": Z}],
                  "stations": [*({"id": n, "axis": "crank", "at": 100 * i} for i, n in enumerate(names)),
                               {"id": "split", "axis": "screw", "at": 0}, {"id": "head", "axis": "screw", "at": -30}]},
        connections=[
            {"id": "cap_screws", "kind": "bolted", "load": LOAD, "members": [member("cap", "clamped", "screw", "head"), member("block", "thread", "screw", "split")]},
            {"id": "mains", "kind": "plain_bearing", "because": "R1", "owner": "crankcase", "stage": "bored", "locates": ["radial", "axial"], "load": LOAD,
             "life": {"from": "requirement.R1"}, "members": [member("block", "housing", "crank"), member("cap", "housing", "crank"), member("shaft", "shaft", "crank")],
             "positions": [{"id": n, "station": n, "role": "fixed" if n == "main3" else "floating"} for n in names]}])


def bolt_through_three():
    """A cover, a gasket and a plate on a case. The gasket is thinner after tightening."""
    size = {"thickness": 10}
    return record(
        components=[part("cover"), part("gasket"), part("plate"), part("case")], occurrences=used("cover", "gasket", "plate", "case"),
        skeleton={"axes": [{"id": "hole", "point": ZERO, "direction": Z}],
                  "stations": [{"id": f"s{i}", "axis": "hole", "at": at} for i, at in enumerate((21.2, 11.2, 10, 0))]},
        groups=[{"id": "joint", "kind": "bolt_circle", "load": LOAD, "preload": {"from": "result.tightening.force"}}],
        connections=[{"id": "screws", "kind": "bolted", "group": "joint", "members": [
            member("cover", "clamped", "hole", "s0", shape={"free": size, "installed": size}),
            member("gasket", "seal", "hole", "s1", shape={"free": {"thickness": 1.5}, "installed": {"thickness": 1.2}}),
            member("plate", "clamped", "hole", "s2", shape={"free": size, "installed": size}),
            member("case", "thread", "hole", "s3")]}])


def welded_frame():
    """Tubes are welded, then the group is machined. The machined faces do not exist on any single tube."""
    return record(
        components=[part("post"), part("beam"), part("motor", "bought"),
                    part("frame", "group", stages=[{"id": "welded", "after": ["corner"]}, {"id": "machined"}],
                         features=[{"id": "mill_pad", "type": "box", "stage": "machined", "inputs": {"operation": "cut"}}])],
        occurrences=[*used("post", "beam", post="frame", beam="frame"), *used("frame", "motor")],
        skeleton={"axes": [{"id": "motor_axis", "point": [0, 0, 500], "direction": X}, {"id": "foot", "point": ZERO, "direction": Z}]},
        connections=[
            {"id": "corner", "kind": "weld", "load": LOAD, "locates": ["axial", "radial", "tilt", "turn"], "members": [member("post", "base", "foot"), member("beam", "side", "motor_axis")]},
            {"id": "motor_foot", "kind": "bolted", "load": LOAD, "members": [member("frame", "thread", {"face": "mill_pad/z-"}), member("motor", "clamped", change="verify_only")]}],
        drawings=[{"id": "weld_sheet", "of": "frame", "stage": "welded"}, {"id": "machining_sheet", "of": "frame", "stage": "machined"}])


def bearing_stack(first="adjusted", second="adjusted"):
    """Two angular contact bearings, adjusted against each other. The preload belongs to the pair."""
    return record(
        components=[part("spindle"), part("housing")], occurrences=used("spindle", "housing"),
        skeleton={"axes": [{"id": "axis", "point": ZERO, "direction": Z}], "stations": [{"id": "front", "axis": "axis", "at": 0}, {"id": "rear", "axis": "axis", "at": 60}]},
        groups=[{"id": "stack", "kind": "bearing_stack", "preload": {"assumed": 300, "why": "light preload, to be confirmed with the supplier"}}],
        connections=[{"id": "support", "kind": "bearing_arrangement", "group": "stack", "because": "R1", "locates": ["radial", "axial"], "load": LOAD, "life": {"from": "requirement.R1"},
                      "members": [member("spindle", "shaft", "axis"), member("housing", "housing", "axis")],
                      "positions": [{"id": "front", "station": "front", "role": first, "bought": {"family": "angular_contact", "size": "7206"}},
                                    {"id": "rear", "station": "rear", "role": second, "bought": {"family": "angular_contact", "size": "7206"}}]}])


def imported_housing(change="add_and_cut", kind="imported"):
    """A new bearing seat on a numbered face of a customer's file."""
    housing = part("housing", kind, **({"file": "a1b2c3.step"} if kind == "imported" else {}))
    return record(
        components=[housing, part("shaft")], occurrences=used("housing", "shaft"),
        skeleton={"axes": [{"id": "axis", "point": ZERO, "direction": Z}], "stations": [{"id": "seat", "axis": "axis", "at": 12}]},
        connections=[{"id": "seat", "kind": "bearing_arrangement", "locates": ["radial", "axial"], "load": LOAD,
                      "members": [member("housing", "housing", {"face": "housing/9f3e21ab.17"}, change=change), member("shaft", "shaft", "axis", "seat")],
                      "positions": [{"id": "only", "station": "seat", "role": "fixed", "bought": {"family": "deep_groove", "size": "6206"}}]}])


def snap_enclosure():
    """The lip puts the lid in place. The hooks only hold it. The hook is bent while it closes."""
    return record(
        components=[part("base"), part("lid")], occurrences=used("base", "lid"),
        skeleton={"axes": [{"id": "close", "point": ZERO, "direction": Z}], "stations": [{"id": "rim", "axis": "close", "at": 30}]},
        groups=[{"id": "closure", "kind": "snap_closure", "load": {"assumed": 40, "why": "force to open by hand"}}],
        connections=[
            {"id": "lip", "kind": "contact", "group": "closure", "locates": ["radial", "axial", "tilt", "turn"], "members": [member("base", "rim", "close", "rim", "add_and_cut"), member("lid", "groove", "close", "rim")]},
            {"id": "hooks", "kind": "snap", "group": "closure", "locates": [], "members": [
                member("base", "catch", "close", "rim"), member("lid", "hook", "close", "rim", "add_and_cut", shape={"free": {"reach": 1.2}, "installed": {"reach": 0}})]}])


def twelve_screws():
    """Two dowels locate the cover. Twelve screws from the skeleton's circle only clamp it."""
    return record(
        components=[part("cover"), part("case")], occurrences=used("cover", "case"),
        skeleton={"axes": [{"id": "axis", "point": ZERO, "direction": Z}], "stations": [{"id": "face", "axis": "axis", "at": 0}],
                  "circles": [{"id": "ring", "axis": "axis", "station": "face", "diameter": "bore + 30", "count": 12},
                              {"id": "pair", "axis": "axis", "station": "face", "diameter": 160, "count": 2, "start": 15}]},
        connections=[
            {"id": "dowels", "kind": "dowel", "locates": ["radial", "turn"], "pattern": {"on": "pair", "copies": [1, 2], "next": 3}, "members": [member("case", "hole", "axis"), member("cover", "hole", "axis")]},
            {"id": "screws", "kind": "bolted", "locates": [], "load": LOAD, "pattern": {"on": "ring", "copies": list(range(1, 13)), "next": 13}, "members": [member("cover", "clamped", "axis"), member("case", "thread", "axis")]}])


def single_bearing(station="shoulder"):
    """The shoulder is made by the connection, so its place must come from the skeleton."""
    return record(
        components=[part("shaft"), part("housing")], occurrences=used("shaft", "housing"),
        skeleton={"axes": [{"id": "axis", "point": ZERO, "direction": X}], "stations": [{"id": "shoulder", "axis": "axis", "at": 25}]},
        connections=[{"id": "bearing", "kind": "bearing_arrangement", "locates": ["radial", "axial"], "load": LOAD,
                      "members": [member("shaft", "shaft", "axis", station), member("housing", "housing", "axis", "shoulder")],
                      "positions": [{"id": "one", "station": "shoulder", "role": "fixed", "bought": {"family": "deep_groove", "size": "6206"}}]}])


CASES = [crankshaft, bolt_through_three, welded_frame, bearing_stack, imported_housing, snap_enclosure, twelve_screws, single_bearing]


def order(data):
    """{step: its place in the order}, after proving that every step comes after everything it needs."""
    steps = plan(data)
    at = {step: i for i, (step, _) in enumerate(steps)}
    assert all(at[before] < at[step] for step, needs in steps for before in needs)
    assert len(at) == len(steps) and steps[0][0] == "skeleton" and steps[-1][0] == "evidence"
    return at


@pytest.mark.parametrize("case", CASES)
def test_each_case_can_be_written_and_has_one_order(case):
    data = case()
    before = deepcopy(data)
    assert plan(data) == plan(deepcopy(data)) and data == before
    order(data)


def test_the_split_bore_is_cut_in_one_piece_after_bolting_but_the_journals_in_the_shaft_alone():
    at = order(crankshaft())
    assert at["place:block"] < at["join:cap_screws"] < at["stage:crankcase.bored"] < at["cut:mains.crankcase"] < at["join:mains"]
    assert "cut:mains.block" not in at and at["cut:mains.shaft"] < at["place:shaft"] < at["join:mains"]
    assert dict(plan(crankshaft()))["cut:mains.shaft"] == ["base:shaft", "skeleton"]


def test_the_grip_uses_the_gasket_as_it_is_after_tightening():
    data = bolt_through_three()
    assert grip(data, "screws") == pytest.approx(21.2)
    del data["connections"][0]["members"][1]["shape"]["installed"]
    assert grip(data, "screws") is None and ("screws", "the installed shape of 'gasket' is not given") in open_points(data)


def test_the_frame_is_machined_after_welding_and_the_motor_comes_after_that():
    at = order(welded_frame())
    assert at["join:corner"] < at["stage:frame.welded"] < at["stage:frame.machined"] < at["cut:motor_foot.frame"] < at["place:frame"] < at["join:motor_foot"]
    assert "cut:motor_foot.motor" not in at


def test_a_checked_housing_is_not_cut_and_a_changed_one_is():
    assert "cut:seat.housing" in order(imported_housing())
    assert "cut:seat.housing" not in order(imported_housing("verify_only")) and "join:seat" in order(imported_housing("verify_only", "bought"))


def test_screws_keep_their_numbers_when_the_count_changes():
    fewer = recount(twelve_screws(), "screws", 10)
    more = recount(fewer, "screws", 12)
    copies = [next(c for c in d["connections"] if c["id"] == "screws")["pattern"]["copies"] for d in (fewer, more)]
    assert copies == [list(range(1, 11)), [*range(1, 11), 13, 14]]
    order(more)


def test_nothing_unconfirmed_can_look_confirmed():
    assert open_points(crankshaft()) == open_points(single_bearing()) == []
    assert open_points(bearing_stack()) == [("stack", "the preload is assumed: light preload, to be confirmed with the supplier")]
    data = single_bearing()
    data["loadcases"][0]["confirmed"] = False
    data["materials"][0]["source"] = None
    del data["connections"][0]["members"][1]["change"]
    assert {where for where, _ in open_points(data)} == {"bearing", "steel"}
    data = welded_frame()
    data["occurrences"].append({"id": "post2", "component": "post", "in": "frame"})
    assert any("all 2 places of 'post'" in text for _, text in open_points(data))


def change(data, *path, to=None):
    """Set or remove one value deep in a record."""
    data = deepcopy(data)
    at = data
    for key in path[:-1]:
        at = at[key]
    if to is None:
        del at[path[-1]]
    else:
        at[path[-1]] = to
    return data


def two_thrust():
    data = crankshaft()
    data["connections"][1]["positions"][0]["role"] = "fixed"
    return data


def swapped_stack():
    data = bolt_through_three()
    rows = data["connections"][0]["members"]
    rows[1], rows[2] = rows[2], rows[1]
    return data


C = "connections"
BROKEN = [
    (lambda: change(change(crankshaft(), C, 1, "owner"), C, 1, "stage"), "share one housing"),
    (lambda: change(crankshaft(), "components", 3, "stages", 0, "after", to=[]), "after they are joined"),
    (lambda: change(crankshaft(), "components", 3, "stages", 0, "after", to=["mains"]), "after they are joined|circle"),
    (two_thrust, "held along its axis more than once"),
    (swapped_stack, "in their order along the screw"),
    (lambda: change(bolt_through_three(), "groups", 0, "load", to={"assumed": 4000}), "needs a reason"),
    (lambda: change(bolt_through_three(), "groups", 0, "load", to=4000), "groups.0.load"),
    (lambda: change(bolt_through_three(), "groups", 0, "load", to={"from": "loadcase.crash"}), "no loadcase 'crash'"),
    (lambda: change(bolt_through_three(), "groups", 0, "load", to={"from": "loadcase.run.torque"}), "no value 'torque'"),
    (lambda: change(welded_frame(), "components", 3, "features", 0, "stage"), "needs the stage"),
    (lambda: change(welded_frame(), C, 0, "members", 0, "at", to={"face": "mill_pad/z-"}), "circle"),
    (lambda: change(welded_frame(), C, 1, "members", 1, "change", to="cut"), "bought, so it can only be checked"),
    (lambda: change(welded_frame(), "occurrences", 2, "in", to="frame"), "contains itself"),
    (lambda: bearing_stack("fixed", "fixed"), "more than once"),
    (lambda: bearing_stack("floating", "floating"), "nothing holds the shaft"),
    (lambda: bearing_stack("fixed", "floating"), "preload needs two"),
    (lambda: imported_housing("cut", "bought"), "can only be checked"),
    (lambda: change(imported_housing(), "components", 0, "file"), "needs its file"),
    (lambda: change(imported_housing(), C, 0, "members", 0, "at", to={"face": "houzing/9f3e21ab.17"}), "nothing makes the face"),
    (lambda: change(snap_enclosure(), C, 1, "locates", to=["axial"]), "both fix 'axial'"),
    (lambda: change(twelve_screws(), C, 1, "locates", to=["radial"]), "both fix 'radial'"),
    (lambda: change(twelve_screws(), "skeleton", "circles", 0, "count", to=11), "12 copies are numbered"),
    (lambda: change(twelve_screws(), C, 1, "pattern", "copies", to=[1] * 12), "its own number"),
    (lambda: single_bearing({"face": "bearing/shoulder"}), "makes itself"),
    (lambda: change(single_bearing(), C, 0, "members", 0, "station", to="sholder"), "not a station"),
    (lambda: change(single_bearing(), C, 0, "members", 0, "diameter", to=30), "diameter"),
]


@pytest.mark.parametrize("broken,message", BROKEN)
def test_a_broken_case_is_refused_with_its_reason(broken, message):
    with pytest.raises(EditError, match=message):
        plan(broken())


def test_the_reason_never_shows_program_text():
    for broken, _ in BROKEN:
        with pytest.raises(EditError) as caught:
            plan(broken())
        assert len(str(caught.value)) < 300 and "pydantic" not in str(caught.value) and "\n" not in str(caught.value)


def test_names_must_be_clear():
    data = single_bearing()
    data["components"][0]["features"][0]["id"] = "bearing"
    with pytest.raises(EditError, match="two different things"):
        Design(data)
