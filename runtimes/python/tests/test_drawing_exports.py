"""Reopen vector exports and verify measured values, units and annotation safety."""

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

import cadquery as cq
import ezdxf
import pytest
from test_drawings import cylinder_ref, drawings, plate, sheet_spec

spec = importlib.util.spec_from_file_location(
    "forma_test_drawing_export", Path(__file__).parents[1] / "drawing_export.py"
)
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


def document(spec=None):
    sheet = drawings.generate_sheet(
        plate(), {"id": "plate"}, spec or sheet_spec(), {"revision": "test"}
    )
    return {"sheets": [sheet]}


def test_round_trip_exports_have_native_dimensions_and_model_units(tmp_path):
    result = document()
    artifacts = exporter.export_drawings(result, tmp_path)
    assert {a["name"].split(".")[-1] for a in artifacts} == {"svg", "pdf", "dxf"}, (
        result["sheets"][0]["issues"]
    )
    assert ET.parse(tmp_path / "drawing-plate.svg").getroot().tag.endswith("svg")
    assert (tmp_path / "drawing-plate.pdf").read_bytes().startswith(b"%PDF-")
    dxf = ezdxf.readfile(tmp_path / "drawing-plate.dxf")
    assert not dxf.audit().errors
    assert dxf.units == 4
    entities = list(dxf.modelspace().query("DIMENSION"))
    sheet = result["sheets"][0]
    assert len(entities) == len(sheet["dimensions"])
    expected = {d["id"]: d for d in sheet["dimensions"]}
    for entity in entities:
        identity, value, unit = [tag.value for tag in entity.get_xdata("FORMA")]
        assert value == pytest.approx(expected[identity]["value"], abs=1e-9)
        assert unit == "mm"
        assert entity.get_measurement() / sheet["scale"] == pytest.approx(
            value, abs=1e-7
        )
        assert entity.dxf.geometry  # Editable DIMENSION with a rendered block.
        assert entity.dxf.text=='<>'


def test_dxf_tolerance_parameters_and_endpoint_regeneration(tmp_path):
    spec=sheet_spec(autoDimensions=False,dimensions=[{'id':'width','kind':'extent','axis':'X','viewId':'top',
        'upperTolerance':.1,'lowerTolerance':.1}])
    result=document(spec)
    assert len(exporter.export_drawings(result,tmp_path))==3
    dxf=ezdxf.readfile(tmp_path/'drawing-plate.dxf')
    dimension=next(iter(dxf.modelspace().query('DIMENSION')))
    style=dimension.override()
    assert style.get('dimtol')==1 and style.get('dimtp')==pytest.approx(.1) and style.get('dimtm')==pytest.approx(.1)
    assert dimension.dxf.text=='<>'
    from ezdxf.math import Vec3
    dimension.dxf.defpoint3=dimension.dxf.defpoint3+Vec3(2*result['sheets'][0]['scale'],0,0)
    assert dimension.get_measurement()/result['sheets'][0]['scale']==pytest.approx(34)
    dimension.override().render()
    rendered=' '.join(e.dxf.text for e in dxf.blocks[dimension.dxf.geometry] if e.dxftype() in {'TEXT','MTEXT'})
    assert '34' in rendered and '32' not in rendered


def test_dxf_basic_dimension_has_frame_and_typed_intent(tmp_path):
    result=document(sheet_spec(autoDimensions=False,dimensions=[{'id':'width','kind':'extent','axis':'X','viewId':'top','basic':True}]))
    assert len(exporter.export_drawings(result,tmp_path))==3
    dxf=ezdxf.readfile(tmp_path/'drawing-plate.dxf')
    dimension=next(iter(dxf.modelspace().query('DIMENSION')))
    assert dimension.get_xdata('FORMA_INTENT')[0].value=='basic'
    assert any(e.dxftype()=='LWPOLYLINE' and e.closed for e in dxf.blocks[dimension.dxf.geometry])


def test_gdt_symbols_are_vectors_and_frames_attach_to_geometry(tmp_path):
    spec = sheet_spec(
        autoDimensions=False,
        datums=[
            {
                "label": "A",
                "viewId": "front",
                "reference": {
                    "kind": "plane",
                    "origin": [0, 0, -2],
                    "direction": [0, 0, 1],
                },
            }
        ],
        controls=[
            {
                "id": "position",
                "viewId": "top",
                "characteristic": "position",
                "reference": cylinder_ref(),
                "toleranceMm": 0.1,
                "datums": ["A"],
                "zone": "diameter",
                "materialCondition": "MMC",
            }
        ],
    )
    result = document(spec)
    assert len(exporter.export_drawings(result, tmp_path)) == 3, result["sheets"][0][
        "issues"
    ]
    sheet = result["sheets"][0]
    assert any(p.get("symbol") == "position" for p in sheet["primitives"])
    assert not any(
        "⌖" in p.get("text", "") or "Ⓜ" in p.get("text", "")
        for p in sheet["primitives"]
    )
    datum = sheet["datums"][0]
    view = next(v for v in sheet["views"] if v["id"] == datum["viewId"])
    point = datum["feature"]["surfacePoint"]
    transform = view["sheetTransform"]
    import numpy as np

    x = transform["x"] + transform["scale"] * np.dot(point, view["basis"]["horizontal"])
    y = transform["y"] - transform["scale"] * np.dot(point, view["basis"]["vertical"])
    assert any(
        p["type"] == "line"
        and p["x1"] == pytest.approx(x)
        and p["y1"] == pytest.approx(y)
        for p in sheet["primitives"]
    )


@pytest.mark.parametrize(
    "change",
    [
        {"scale": 100},
        {"notes": ["Note " + str(i) for i in range(20)]},
        {"notes": ["Unsupported \U0001f9d0"]},
    ],
)
def test_invalid_layout_or_missing_glyph_blocks_all_exports(tmp_path, change):
    result = document(sheet_spec(**change))
    assert not exporter.export_drawings(result, tmp_path)
    assert result["status"] == "unresolved"
    assert not result["sheets"][0]["releaseEligible"]
    assert not list(tmp_path.iterdir())


def test_native_section_hatching_is_exported(tmp_path):
    result = document(
        sheet_spec(
            autoDimensions=False,
            views=[
                {
                    "id": "cut",
                    "kind": "section",
                    "sectionAxis": "Z",
                    "sectionOffsetMm": 0,
                }
            ],
        )
    )
    assert len(exporter.export_drawings(result, tmp_path)) == 3, result["sheets"][0][
        "issues"
    ]
    assert any(p.get("hatch") for p in result["sheets"][0]["primitives"])


def test_removed_reference_never_creates_export(tmp_path):
    spec = sheet_spec(
        autoDimensions=False,
        dimensions=[
            {
                "id": "bore",
                "viewId": "top",
                "kind": "diameter",
                "reference": {**cylinder_ref(), "origin": [100, 0, 0]},
            }
        ],
    )
    result = document(spec)
    assert not exporter.export_drawings(result, tmp_path)
    assert result["status"] == "unresolved" and not list(tmp_path.iterdir())


def test_fresh_step_validator_generates_bound_drawing_artifacts_without_source(
    tmp_path,
):
    import json

    import cadquery as cq
    from test_runtime import validate

    inputs = tmp_path / "accepted"
    inputs.mkdir()
    output = tmp_path / "verified"
    output.mkdir()
    spec = sheet_spec()
    manifest = {
        "schemaVersion": 1,
        "units": "mm",
        "rootComponentId": "plate",
        "instances": [],
        "components": [
            {
                "id": "plate",
                "name": "Plate",
                "kind": "solid",
                "source": "parts/missing.py",
                "dependencies": [],
                "parameters": {},
                "color": "#b8c9a5",
            }
        ],
        "drawings": [spec],
    }
    cq.exporters.export(plate(), str(inputs / "plate.step"))
    identity = {"candidate": "native-step-qualification"}
    for name, value in [
        ("manifest", manifest),
        ("requirements", []),
        ("identity", identity),
    ]:
        (inputs / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
    validate(inputs, output)
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert report["identity"] == identity and report["drawings"]["identity"] == identity
    assert len([a for a in report["artifacts"] if a["kind"] == "drawing"]) == 4
    assert report["drawings"]["status"] == "draft"
    assert not list(inputs.rglob("*.py"))


def test_sixty_occurrence_drawing_bom_and_balloon_share_validated_identity(tmp_path):
    import json

    import cadquery as cq
    from test_runtime import validate

    inputs = tmp_path / "accepted"
    inputs.mkdir()
    output = tmp_path / "verified"
    output.mkdir()
    shape = cq.Workplane("XY").box(8, 8, 4).faces(">Z").workplane().hole(2).val()
    assembly = cq.Assembly(name="assembly")
    instances = []
    occurrences = {}
    for index in range(60):
        iid = f"plate_{index}"
        position = [index % 10 * 12, index // 10 * 12, 0]
        loc = cq.Location(cq.Vector(*position))
        assembly.add(shape, name=iid, loc=loc)
        instances.append(
            {
                "id": iid,
                "definitionId": "plate",
                "parentId": None,
                "name": iid,
                "frame": {"position": position, "rotation": [0, 0, 0]},
            }
        )
        occurrences[iid] = shape.moved(loc)
    spec = sheet_spec(
        id="assembly_sheet",
        componentId="assembly",
        autoDimensions=False,
        includeBom=True,
    )
    definitions = [
        {
            "id": "plate",
            "name": "Plate",
            "kind": "solid",
            "source": "parts/missing.py",
            "dependencies": [],
            "parameters": {},
            "color": "#b8c9a5",
            "partMetadata": {"partNumber": "QUAL-PLATE", "revision": "TEST"},
        },
        {
            "id": "assembly",
            "name": "Grid",
            "kind": "assembly",
            "source": "assemblies/missing.py",
            "dependencies": ["plate"],
            "parameters": {},
            "color": "#b8c9a5",
        },
    ]
    manifest = {
        "schemaVersion": 1,
        "units": "mm",
        "rootComponentId": "assembly",
        "instances": instances,
        "components": definitions,
        "drawings": [spec],
    }
    cq.exporters.export(shape, str(inputs / "plate.step"))
    cq.exporters.export(assembly.toCompound(), str(inputs / "assembly.step"))
    identity = {"candidate": "sixty-accepted-occurrences"}
    for name, value in [
        ("manifest", manifest),
        ("requirements", []),
        ("identity", identity),
    ]:
        (inputs / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
    validate(inputs, output)
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert report["assemblyPlacement"]["solidChecks"] == 60
    sheet = report["drawings"]["sheets"][0]
    assert sheet["status"] == "draft", sheet["issues"]
    assert (
        sheet["bom"]["identity"] == identity
        and sheet["bom"]["flat"][0]["quantity"] == 60
    )
    balloon = sheet["balloons"][0]
    assert (
        balloon["item"] == "1"
        and balloon["quantity"] == 60
        and len(balloon["occurrenceIds"]) == 60
    )
    actual = occurrences[balloon["anchorOccurrenceId"]]
    assert any(
        v.Center().toTuple() == pytest.approx(balloon["anchor"], abs=1e-6)
        for v in actual.Vertices()
    )
    assert (output / "drawing-assembly_sheet.pdf").exists()


def test_plane_angle_exports_as_native_angular_dimension(tmp_path):
    import cadquery as cq
    shape=cq.Workplane('XZ').polyline([(0,0),(20,0),(20,20)]).close().extrude(10).val()
    features=drawings.feature_inventory(shape)
    base=next(f for f in features if f['kind']=='plane' and abs(f['direction'][2])>1-1e-8)
    slope=next(f for f in features if f['kind']=='plane' and abs(f['direction'][0])>.6 and abs(f['direction'][2])>.6)
    ref=lambda f:{k:f[k] for k in ('kind','origin','direction')}
    spec=sheet_spec(autoDimensions=False,views=[{'id':'front','kind':'front'}],dimensions=[{
        'id':'angle','kind':'angle','viewId':'front','reference':ref(base),'secondReference':ref(slope),'offsetMm':10}])
    result={'sheets':[drawings.generate_sheet(shape,{'id':'plate'},spec,{})]}
    assert len(exporter.export_drawings(result,tmp_path))==3,result['sheets'][0]['issues']
    dxf=ezdxf.readfile(tmp_path/'drawing-plate.dxf')
    dimension=next(iter(dxf.modelspace().query('DIMENSION')))
    assert dimension.dimtype==2
    assert dimension.get_measurement()==pytest.approx(45,abs=1e-7)
    assert dimension.get_xdata('FORMA')[1].value==pytest.approx(45,abs=1e-7)


def finished(shape, tmp_path, **changes):
    """Draw one part with automatic sizes, export it, and check the DXF against the measured sizes."""
    sheet = drawings.generate_sheet(shape, {"id": "plate"}, sheet_spec(**changes), {})
    artifacts = exporter.export_drawings({"sheets": [sheet]}, tmp_path)
    assert len(artifacts) == 3, sheet["issues"]
    scales = {v["id"]: v["sheetTransform"]["scale"] for v in sheet["views"]}
    values = {d["id"]: (d["value"], scales[d["viewId"]]) for d in sheet["dimensions"]}
    entities = list(ezdxf.readfile(tmp_path / "drawing-plate.dxf").modelspace().query("DIMENSION"))
    assert len(entities) == len(values)
    for entity in entities:
        value, scale = values[entity.get_xdata("FORMA")[0].value]
        assert entity.get_measurement() / scale == pytest.approx(value, abs=1e-6)
    return sheet, [d["text"] for d in sheet["dimensions"]]


def test_faces_on_one_centre_line_no_longer_block_the_drawing(tmp_path):
    """A bearing seat: a small bore and a larger one on the same axis."""
    block = cq.Workplane("XY").box(80, 80, 30).faces(">Z").workplane().cboreHole(40, 52, 15).val()
    _, texts = finished(block, tmp_path)
    assert texts.count("Ø40") == 1 and texts.count("Ø52") == 1


@pytest.mark.parametrize("axis", ["X", "Y", "Z"])
def test_a_stepped_shaft_gets_its_diameters_and_lengths(tmp_path, axis):
    points = [(0, 0), (0, 12.5), (23, 12.5), (23, 16), (157, 16), (157, 12.5), (245, 12.5), (245, 0)]
    shaft = cq.Workplane("XY").polyline(points).close().revolve(360, (0, 0, 0), (1, 0, 0))
    turn = {"X": None, "Y": (0, 0, 1), "Z": (0, 1, 0)}[axis]
    shaft = shaft.rotate((0, 0, 0), turn, 90) if turn else shaft
    sheet, texts = finished(shaft.val(), tmp_path)
    assert {"2× Ø25", "Ø32", "245"} <= set(texts)
    lengths = {d["value"] for d in sheet["dimensions"] if d["kind"] == "distance"}
    assert sorted(lengths) in (pytest.approx([23, 157]), pytest.approx([88, 222]))  # from either end
    # As large as a normal sheet allows, instead of half the size.
    assert sheet["scale"] >= 0.5


def test_equal_holes_on_a_circle_share_one_note(tmp_path):
    flange = cq.Workplane("XY").circle(50).extrude(10).faces(">Z").workplane().polarArray(35, 0, 360, 6).hole(9)
    _, texts = finished(flange.val(), tmp_path)
    assert "6× Ø9 equally spaced on Ø70" in texts and "Ø100" in texts


def test_a_bore_with_a_keyway_is_still_given_by_its_diameter(tmp_path):
    hub = cq.Workplane("XY").circle(40).circle(12.5).extrude(30).cut(cq.Workplane("XY").box(8, 8, 60).translate((0, 12.5, 15)))
    _, texts = finished(hub.val(), tmp_path)
    assert "Ø25" in texts and "R12.5" not in texts


def test_labels_do_not_cover_each_other_and_missing_sizes_are_said(tmp_path):
    part = cq.Workplane("XY").box(120, 80, 12).faces(">Z").workplane().rarray(60, 40, 2, 2).hole(9).faces(">Z").workplane().hole(30)
    part = part.edges("|Z and >X").chamfer(6)
    sheet, _ = finished(part.val(), tmp_path)
    boxes = []
    for p in sheet["primitives"]:
        if p["type"] == "text" and p["annotationId"]:
            w = exporter.label_width(p["text"])
            x = p["x"] - {"start": 0, "middle": w / 2, "end": w}[p["anchor"]]
            boxes.append((x, p["y"] - 2.8, x + w, p["y"]))
    assert len(boxes) == len(sheet["dimensions"]) >= 8
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]), (a, b)
    assert sheet["facesLeftOut"] == 2
    assert any("2 sloped or curved faces" in p.get("text", "") for p in sheet["primitives"])


def test_a_size_set_by_hand_replaces_the_automatic_one(tmp_path):
    by_hand = {"id": "bore", "viewId": "top", "kind": "diameter", "reference": cylinder_ref(), "upperTolerance": 0.1, "lowerTolerance": 0}
    sheet, texts = finished(plate(), tmp_path, dimensions=[by_hand])
    assert len([d for d in sheet["dimensions"] if d["kind"] == "diameter"]) == 1


def test_scales_are_written_the_usual_way():
    assert [exporter.scale_text(x) for x in (0.4, 0.5, 0.25, 1, 2.5, 0.01)] == ["1:2.5", "1:2", "1:4", "1:1", "2.5:1", "1:100"]


def test_a_through_hole_and_a_blind_one_get_their_own_notes(tmp_path):
    part = cq.Workplane("XY").box(80, 40, 20).faces(">Z").workplane().pushPoints([(-20, 0)]).hole(10).faces(">Z").workplane().pushPoints([(20, 0)]).hole(10, 8)
    _, texts = finished(part.val(), tmp_path)
    assert texts.count("Ø10") == 2 and "2× Ø10" not in texts


def test_the_leader_of_two_merged_bores_ends_on_metal_and_a_slot_is_located(tmp_path):
    part = cq.Workplane("XY").box(120, 80, 20)
    for x in (-21, 21):
        part = part.cut(cq.Workplane("XY").center(x, 0).circle(24).extrude(10))
    assert part.val().isValid()
    part = part.cut(cq.Workplane("XY").center(0, -32).slot2D(30, 8).extrude(40, both=True))
    sheet, texts = finished(part.val(), tmp_path)
    assert "2× Ø48" in texts and "2× R4" in texts
    # Slot centre lines, from the lowest edges of the part.
    values = [d["value"] for d in sheet["dimensions"] if d["kind"] == "distance"]
    for expected in (49, 71, 8):
        assert any(v == pytest.approx(expected) for v in values), (expected, values)
    note = next(d for d in sheet["dimensions"] if d["text"] == "2× Ø48")
    view = next(v for v in sheet["views"] if v["id"] == note["viewId"])
    to = view["sheetTransform"]
    tip = next(p for p in sheet["primitives"] if p.get("annotationId") == note["id"] and p["type"] == "line")
    x, y = (tip["x1"] - to["x"]) / to["scale"], (to["y"] - tip["y1"]) / to["scale"]
    assert min((x + s) ** 2 + y**2 for s in (-21, 21)) == pytest.approx(24**2, rel=1e-3)
    assert max((x + s) ** 2 + y**2 for s in (-21, 21)) >= 24**2 - 1e-3  # not inside the other bore


def drone_frame():
    """A flat plate with four arms, 20 holes and two slots."""
    m, h, sides = 77.7817, 8, [(1, 1, 45), (-1, 1, 135), (-1, -1, 225), (1, -1, 315)]
    flat = (True, True, False)
    body = cq.Workplane("XY").box(64, 64, 3, centered=flat)
    for x, y, turn in sides:
        body = body.union(cq.Workplane("XY").box(100, 12, 3, centered=flat).rotate((0, 0, 0), (0, 0, 1), turn)
                          .translate((42.4264 * x, 42.4264 * y, 0)))
        body = body.union(cq.Workplane("XY").box(24, 24, 6, centered=flat).edges("|Z").fillet(3).translate((m * x, m * y, 0)))
    holes = [(x * m + dx, y * m + dy) for x, y, _ in sides for dx in (-h, h) for dy in (-h, h)]
    holes += [(x * 15.25, y * 15.25) for x, y, _ in sides]
    below = cq.Workplane("XY").workplane(offset=-1)
    return body.cut(below.pushPoints(holes).circle(1.6).extrude(11)).cut(
        below.pushPoints([(0, 22), (0, -22)]).slot2D(45, 4.5).extrude(5)).val()


@pytest.mark.parametrize(("asked", "expected"), [(None, 0.25), (0.5, 0.5), (1, 1)])
def test_a_part_with_many_holes_keeps_a_readable_scale(asked, expected):
    """Its sizes once filled an A4 sheet on their own and pushed the part to 1:200."""
    sheet = drawings.generate_sheet(drone_frame(), {"id": "plate"}, sheet_spec(
        paper="A4", scale=asked, views=[{"id": k, "kind": k} for k in ("top", "front")]), {"revision": "test"})
    before = {d["id"]: d["kind"] for d in sheet["dimensions"]}
    exporter.layout_sheet(sheet)
    after = {d["id"] for d in sheet["dimensions"]}
    fits = not sheet["issues"]
    assert sheet["scale"] == expected and fits == (asked != 1)
    # Only hole positions may go, and the sheet counts them. If nothing helps, every size stays.
    gone = [kind for name, kind in before.items() if name not in after]
    assert sheet["sizesLeftOut"] == len(gone) and set(gone) <= {"distance"} and bool(gone) == fits
