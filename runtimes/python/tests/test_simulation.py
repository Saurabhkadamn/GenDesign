"""Simulation results compared with closed-form engineering solutions."""
import json
import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio  # noqa: E402

E, NU, RHO = 210000, 0.3, 7850
STEEL = {"name": "Test steel", "youngMPa": E, "poisson": NU, "densityKgM3": RHO, "yieldMPa": 355,
         "conductivityWmK": 50, "expansionPerK6": 12}


def F(fid, kind, **inputs):
    return {"id": fid, "type": kind, "inputs": inputs}


def study(tmp_path, features, spec, bodies=("b",), **extra):
    root, out = tmp_path / "in", tmp_path / "out"
    root.mkdir(), out.mkdir()
    model = {"features": features, "bodies": [{"id": b, "properties": STEEL} for b in bodies], **extra}
    (root / "studio.json").write_text(json.dumps({"action": "simulate", "model": model, "study": spec}))
    studio.execute(root, out)
    result = json.loads((out / "studio-result.json").read_text())
    if result["status"] == "done":
        assert (out / "study-view.json").stat().st_size > 1000
    return result


def beam(length=100, b=10, h=10):
    return [F("b", "box", length=length, width=b, height=h)]


LEFT, RIGHT = {"normal": "-X"}, {"normal": "+X"}


def test_cantilever_bending(tmp_path):
    r = study(tmp_path, beam(), {"type": "static", "quality": "fast", "fixtures": [{"type": "fixed", "faces": [LEFT]}],
              "loads": [{"type": "force", "faces": [RIGHT], "vector": [0, 0, -100]}], "limits": {"maxMoveMm": 1}})["study"]
    inertia = 10**4 / 12
    theory = 100 * 100**3 / 3 / E / inertia + 100 * 100 * 1.2 / (E / 2 / (1 + NU) * 100)
    assert r["results"]["maxMoveMm"] == pytest.approx(theory, rel=0.01)
    assert r["balance"]["supportsN"] == pytest.approx([0, 0, 100], abs=1e-3)
    assert r["balance"]["error"] < 1e-5
    assert r["status"] == "passed" and r["reliable"]["move"]


def test_shaft_torsion(tmp_path):
    r = study(tmp_path, [F("b", "cylinder", diameter=20, height=100)], {"type": "static", "quality": "normal",
              "fixtures": [{"type": "fixed", "faces": [{"normal": "-Z"}]}],
              "loads": [{"type": "moment", "faces": [{"normal": "+Z"}], "vector": [0, 0, 100000]}]})["study"]
    polar = math.pi * 20**4 / 32
    shear = 100000 * 10 / polar
    assert r["results"]["maxStressMPa"] == pytest.approx(math.sqrt(3) * shear, rel=0.04)
    assert r["results"]["maxMoveMm"] == pytest.approx(100000 * 100 / (E / 2 / (1 + NU)) / polar * 10, rel=0.02)


def test_thick_cylinder_pressure(tmp_path):
    r = study(tmp_path, [F("b", "cylinder", diameter=80, inner_diameter=40, height=20)], {"type": "static",
              "quality": "normal", "fixtures": [{"type": "slider", "faces": [{"normal": "-Z"}, {"normal": "+Z"}]},
              {"type": "displacement", "faces": [{"normal": "-Z"}], "value": [None, None, 0]}],
              "loads": [{"type": "pressure", "faces": [{"hole": True}], "value": 50}]})
    # Only the axial direction is held: the solver must name the freedoms left.
    assert r["status"] == "failed" and "slide along X" in r["message"] and "turn about Z" in r["message"]


def test_plate_with_hole_stress_concentration(tmp_path):
    features = [F("b", "box", length=200, width=100, height=5),
                F("h", "hole", face={"normal": "+Z"}, positions=[[0, 0]], diameter=20)]
    r = study(tmp_path, features, {"type": "static", "quality": "fine", "fixtures": [{"type": "fixed", "faces": [LEFT]}],
              "loads": [{"type": "force", "faces": [RIGHT], "vector": [50000, 0, 0]}]})["study"]
    # Howland: d/W = 0.2, net-section Kt 2.51 -> gross 3.14
    assert r["results"]["maxStressMPa"] == pytest.approx(100 * 3.14, rel=0.07)


def test_self_weight_and_spin(tmp_path):
    r = study(tmp_path, beam(100, 20, 20), {"type": "static", "quality": "fast", "fixtures": [{"type": "fixed", "faces": [LEFT]}],
              "loads": [{"type": "gravity", "direction": "-Z"}]})["study"]
    assert r["balance"]["supportsN"][2] == pytest.approx(100 * 20 * 20 * RHO * 1e-9 * 9.80665, rel=1e-4)


def test_thermal_expansion_free_and_blocked(tmp_path):
    spec = {"type": "static", "quality": "fast", "loads": [{"type": "temperature", "value": 100}]}
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    corner = [{"type": "displacement", "faces": [LEFT], "value": [0, None, None]},
              {"type": "displacement", "faces": [{"normal": "-Y"}], "value": [None, 0, None]},
              {"type": "displacement", "faces": [{"normal": "-Z"}], "value": [None, None, 0]}]
    free = study(tmp_path / "a", beam(), {**spec, "fixtures": corner})["study"]
    d = 12e-6 * 100
    assert free["results"]["maxMoveMm"] == pytest.approx(d * math.sqrt(100**2 + 10**2 + 10**2), rel=1e-3)
    assert free["results"]["maxStressMPa"] < 0.01
    blocked = study(tmp_path / "b", beam(), {**spec, "fixtures": [*corner,
        {"type": "displacement", "faces": [RIGHT], "value": [0, None, None]}]})["study"]
    assert blocked["results"]["maxStressMPa"] == pytest.approx(E * d, rel=1e-3)


def bar_root(length, b, h):
    return math.sqrt(E * (b * h**3 / 12) / (RHO * 1e-12 * b * h * length**4)) / 2 / math.pi


def test_vibration_held(tmp_path):
    b, h, length = 20, 10, 200
    root = bar_root(length, b, h)
    held = study(tmp_path, beam(length, b, h), {"type": "modal", "quality": "fast", "modes": 3,
                 "fixtures": [{"type": "fixed", "faces": [LEFT]}], "limits": {"minFrequencyHz": 150}})["study"]
    assert held["results"]["frequenciesHz"][0] == pytest.approx(1.8751**2 * root, rel=0.01)
    assert held["status"] == "passed"


def test_vibration_free(tmp_path):
    b, h, length = 20, 10, 200
    root = bar_root(length, b, h)
    free = study(tmp_path, beam(length, b, h), {"type": "modal", "quality": "fast", "modes": 2})["study"]
    assert free["results"]["freeMotions"] == 6
    assert free["results"]["frequenciesHz"][0] == pytest.approx(4.7300**2 * root, rel=0.015)


def test_column_buckling(tmp_path):
    r = study(tmp_path, beam(200), {"type": "buckling", "quality": "fast", "modes": 2, "fixtures": [{"type": "fixed", "faces": [LEFT]}],
              "loads": [{"type": "force", "faces": [RIGHT], "vector": [-1000, 0, 0]}], "limits": {"minBucklingFactor": 3}})["study"]
    assert r["results"]["factors"][0] == pytest.approx(math.pi**2 * E * (10**4 / 12) / (4 * 200**2) / 1000, rel=0.01)
    assert r["status"] == "passed"


def test_a_pulled_part_does_not_buckle(tmp_path):
    r = study(tmp_path, beam(100), {"type": "buckling", "quality": "fast", "modes": 2, "fixtures": [{"type": "fixed", "faces": [LEFT]}],
              "loads": [{"type": "force", "faces": [RIGHT], "vector": [1000, 0, 0]}]})
    assert r["status"] == "failed" and "make it buckle" in r["message"]


def test_vibration_of_a_round_rod_finds_both_of_every_pair(tmp_path):
    """A round rod bends the same way in two directions, so its bending frequencies come in equal pairs."""
    r = study(tmp_path, [F("b", "cylinder", diameter=20, height=100)], {"type": "modal", "quality": "fast", "modes": 5,
              "fixtures": [{"type": "fixed", "faces": [{**LEFT, "normal": "-Z"}]}]})["study"]
    hz = r["results"]["frequenciesHz"]
    twist = math.sqrt(E / (2 * (1 + NU)) / (RHO * 1e-12)) / 400
    found = min(hz, key=lambda x: abs(x - twist))
    assert found == pytest.approx(twist, rel=0.002)
    bends = [x for x in hz if x != found]
    assert bends[0::2] == pytest.approx(bends[1::2], rel=1e-3)


def test_heat_through_a_rod_with_cooling(tmp_path):
    film, k, length = 200, 50, 100
    r = study(tmp_path, [F("b", "cylinder", diameter=20, height=length)], {"type": "thermal", "quality": "fast",
              "fixtures": [{"type": "fixed_temperature", "faces": [{"normal": "-Z"}], "value": 100},
                           {"type": "convection", "faces": [{"normal": "+Z"}], "film": film, "value": 20}],
              "limits": {"maxTemperature": 120}})["study"]
    flux = 80 / (length * 1e-3 / k + 1 / film)
    assert r["results"]["minTemperature"] == pytest.approx(20 + flux / film, rel=0.005)
    watts = {f["name"]: f["watts"] for f in r["results"]["heatFlowsW"]}
    assert watts["convection"] == pytest.approx(-flux * math.pi * 0.01**2, rel=0.01)
    assert r["balance"]["error"] < 1e-5


def test_bonded_assembly_of_two_materials(tmp_path):
    soft = {**STEEL, "youngMPa": 70000, "poisson": 0.0}
    hard = {**STEEL, "poisson": 0.0}
    features = [F("b", "box", length=50, width=10, height=10), F("c", "box", length=50, width=10, height=10,
                position=[50, 0, 0], operation="new")]
    root, out = tmp_path / "in", tmp_path / "out"
    root.mkdir(), out.mkdir()
    (root / "studio.json").write_text(json.dumps({"action": "simulate", "model": {"features": features, "bodies": [
        {"id": "b", "properties": hard}, {"id": "c", "properties": soft}]}, "study": {"type": "static", "quality": "fast",
        "fixtures": [{"type": "fixed", "part": "b", "faces": [LEFT]}],
        "loads": [{"type": "force", "part": "c", "faces": [RIGHT], "vector": [10000, 0, 0]}]}}))
    studio.execute(root, out)
    r = json.loads((out / "studio-result.json").read_text())["study"]
    assert r["results"]["maxMoveMm"] == pytest.approx(100 * 50 / E + 100 * 50 / 70000, rel=0.01)
    assert any("glued" in note for note in r["assumptions"])


def test_sharp_corner_is_reported_not_trusted(tmp_path):
    features = [F("b", "box", length=60, width=20, height=10), F("w", "box", length=10, width=20, height=50, position=[-25, 0, 0])]
    r = study(tmp_path, features, {"type": "static", "quality": "normal", "fixtures": [{"type": "fixed", "faces": [RIGHT_END]}],
              "loads": [{"type": "force", "faces": [{"normal": "+Z", "extreme": "+Z"}], "vector": [2000, 0, 0]}],
              "limits": {"safetyFactor": 1.1}})["study"]
    assert not r["reliable"]["stress"]
    assert r["status"] in ("not_checked", "failed") and any("sharp" in w for w in r["warnings"])


RIGHT_END = {"normal": "+X", "extreme": "+X"}


def test_missing_material_is_explained(tmp_path):
    r = study(tmp_path, beam(), {"type": "static", "fixtures": [], "loads": []}, bodies=())
    assert r["status"] == "failed" and "material" in r["message"]


@pytest.mark.parametrize("hold", ["face", "hole"])
def test_a_support_under_the_load_is_not_a_strength_check(tmp_path, hold):
    """The underside of a plate and its arm is one face. Holding it holds the arm too."""
    features = [F("b", "box", length=30, width=30, height=3), F("arm", "box", length=60, width=10, height=3, position=[40, 0, 0]),
                F("bore", "cylinder", diameter=6, height=5, position=[0, 0, -1], operation="cut"),
                F("pad", "cylinder", diameter=10, height=2, position=[65, 0, 3])]
    held = {"feature": "b", "normal": "-Z"} if hold == "face" else {"feature": "bore", "kind": "cylinder"}
    r = study(tmp_path, features, {"type": "static", "quality": "fast", "fixtures": [{"type": "fixed", "faces": [held]}],
              "loads": [{"type": "force", "faces": [{"feature": "pad", "normal": "+Z"}], "vector": [0, 0, 12]}],
              "limits": {"safetyFactor": 2}})["study"]
    told = any("right behind the load" in w for w in r["warnings"])
    assert told == (hold == "face"), r["warnings"]
    if told:
        assert r["status"] == "not_checked" and not r["reliable"]["stress"]
