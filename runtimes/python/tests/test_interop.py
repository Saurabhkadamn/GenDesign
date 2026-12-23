"""Files from other programs: every format opens again with the same size and volume."""
from pathlib import Path
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import interop  # noqa: E402
from feature_engine import volume  # noqa: E402


def items(*shapes):
    return [{"id": f"part{i}", "body": f"part{i}", "name": f"Part {i}", "shape": s, "location": cq.Location(), "color": "#808080"}
            for i, s in enumerate(shapes)]


def block(x=20, y=20, z=10, at=(0, 0, 0)):
    return cq.Workplane().box(x, y, z).translate(at).val()


@pytest.mark.parametrize("kind", ["step", "step242", "iges", "brep", "stl", "3mf", "obj", "glb"])
def test_touching_parts_stay_separate_solids(tmp_path, kind):
    """A cover lying on a housing shares its edges; that is not a hole in the mesh."""
    parts = [block(), block(at=(0, 0, 10)), block(at=(20, 0, 0)), block(10, 10, 5, at=(0, 0, 17.5))]
    made = interop.export(items(*parts), tmp_path, [kind], "set", {})
    assert made[0]["ok"]
    shape, _ = interop.load_shape(tmp_path / made[0]["name"])
    assert len(shape.Solids()) == 4
    assert volume(shape) == pytest.approx(3 * 4000 + 500, rel=1e-6)


def test_hollow_mesh_keeps_its_space(tmp_path):
    ball = block(30, 30, 30).cut(cq.Workplane().sphere(8).val())
    interop.export(items(ball), tmp_path, ["stl"], "hollow", {})
    shape, _ = interop.load_shape(next(tmp_path.glob("*.stl")))
    assert len(shape.Solids()) == 1 and len(shape.Solids()[0].Shells()) == 2
    assert volume(shape) == pytest.approx(volume(ball), rel=2e-3)


def test_open_mesh_is_refused(tmp_path):
    import trimesh
    mesh = trimesh.creation.box((10, 10, 10))
    trimesh.Trimesh(mesh.vertices, mesh.faces[1:], process=False).export(tmp_path / "open.stl")
    with pytest.raises(interop.ImportProblem, match="holes"):
        interop.load_shape(tmp_path / "open.stl")


def test_inside_out_mesh_is_turned(tmp_path):
    import trimesh
    mesh = trimesh.creation.box((10, 10, 10))
    trimesh.Trimesh(mesh.vertices, mesh.faces[:, ::-1], process=False).export(tmp_path / "flipped.stl")
    assert volume(interop.load_shape(tmp_path / "flipped.stl")[0]) == pytest.approx(1000)


def test_drawing_text_and_dimensions_are_read(tmp_path):
    interop.export(items(block()), tmp_path, ["views_dxf"], "part", {})
    found = interop.inspect_file(next(tmp_path.glob("*.dxf")))
    assert found["usable"] and "FRONT" in found["text"] and 20 in found["dimensions"]


def pdf(path, *pages, **options):
    from reportlab.pdfgen import canvas
    page = canvas.Canvas(str(path), **options)
    for lines in pages:
        for i, line in enumerate(lines):
            page.drawString(72, 700 - 20 * i, line)
        page.rect(72, 72, 100, 50)
        page.showPage()
    page.save()
    return path


def test_pdf_drawing_text_and_dimensions_are_read(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["DRIVE SHAFT", "\u00d825 h7", "120 \u00b10.1"], ["Material: 42CrMo4"])
    found = interop.inspect_file(path)
    assert found["usable"] and found["pages"] == 2 and found["advice"] is None
    assert all(w in found["text"][0] for w in ("DRIVE SHAFT", "\u00d825 h7", "120 \u00b10.1")) and "42CrMo4" in found["text"][1]


def test_pdf_without_text_asks_for_a_picture(tmp_path):
    found = interop.inspect_file(pdf(tmp_path / "scan.pdf", []))
    assert not found["usable"] and "image" in found["advice"]


def test_locked_and_broken_pdfs_give_advice(tmp_path):
    with pytest.raises(interop.ImportProblem, match="password"):
        interop.inspect_file(pdf(tmp_path / "locked.pdf", ["x"], encrypt="open-me"))
    whole = pdf(tmp_path / "b.pdf", ["x"]).read_bytes()
    for name, data in (("text.pdf", b"not a pdf at all"), ("half.pdf", whole[:len(whole) // 3]), ("empty.pdf", b"")):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(interop.ImportProblem, match="damaged"):
            interop.inspect_file(tmp_path / name)
