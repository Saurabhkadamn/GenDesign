"""Read existing designs in and write checked files out.

Every exported file is opened again and compared with the design before it is
offered for download.
"""

from __future__ import annotations

import math
from pathlib import Path

import cadquery as cq
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESControl import IGESControl_Reader, IGESControl_Writer
from OCP.Interface import Interface_Static
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

SOLID_FORMATS = {".step", ".stp", ".iges", ".igs", ".brep"}
MESH_FORMATS = {".stl", ".obj", ".ply", ".off", ".3mf", ".glb"}
MAX_TRIANGLES = 20000
NATIVE = {
    ".sldprt": "SOLIDWORKS", ".sldasm": "SOLIDWORKS", ".slddrw": "SOLIDWORKS", ".catpart": "CATIA",
    ".catproduct": "CATIA", ".catdrawing": "CATIA", ".ipt": "Inventor", ".iam": "Inventor", ".prt": "NX or Creo",
    ".asm": "Creo or Solid Edge", ".par": "Solid Edge", ".f3d": "Fusion", ".x_t": "Parasolid", ".x_b": "Parasolid",
    ".sat": "ACIS", ".jt": "JT", ".3dm": "Rhino", ".dwg": "AutoCAD", ".fcstd": "FreeCAD",
}


class ImportProblem(ValueError):
    pass


def kind_of(name):
    suffix = Path(name).suffix.lower()
    if suffix in NATIVE:
        target = "DXF" if suffix in (".dwg", ".slddrw", ".catdrawing") else "STEP"
        raise ImportProblem(f"{suffix} is a closed {NATIVE[suffix]} format that cannot be read here. "
                            f"In that program use Save As or Export to {target}, then upload the {target} file.")
    if suffix in SOLID_FORMATS:
        return "solid"
    if suffix in MESH_FORMATS:
        return "mesh"
    if suffix == ".dxf":
        return "dxf"
    if suffix == ".pdf":
        return "pdf"
    if suffix in (".png", ".jpg", ".jpeg", ".webp"):
        return "image"
    raise ImportProblem(f"This application cannot read {suffix or 'files without an extension'}. Use STEP, IGES, BREP, STL, OBJ, "
                        "PLY, 3MF, GLB, DXF, PDF or an image.")


def sew(shape, tolerance=0.01):
    sewing = BRepBuilderAPI_Sewing(tolerance)
    for face in shape.Faces():
        sewing.Add(face.wrapped)
    sewing.Perform()
    solids = []
    for shell in cq.Shape.cast(sewing.SewedShape()).Shells():
        maker = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell.wrapped))
        if shell.isValid() and shell.Closed() and maker.IsDone():
            solid = cq.Shape.cast(maker.Solid())
            if solid.Volume() < 0:
                solid = cq.Shape.cast(solid.wrapped.Reversed())
            if solid.isValid() and solid.Volume() > 0:
                solids.append(solid)
    return solids


def load_shape(path):
    path = Path(path)
    suffix, kind = path.suffix.lower(), kind_of(path.name)
    if kind == "mesh":
        return load_mesh(path)
    if kind != "solid":
        raise ImportProblem("This file has no solid geometry. Use it in a sketch or as a reference instead.")
    if suffix in (".step", ".stp"):
        shape = _step(path)
    elif suffix in (".iges", ".igs"):
        reader = IGESControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise ImportProblem("This IGES file cannot be read.")
        reader.TransferRoots()
        shape = cq.Shape.cast(reader.OneShape())
    else:
        from steps import read_brep
        shape = read_brep(path)
    facts = {"format": suffix[1:].upper(), "source": "solid"}
    if not shape.Solids() and shape.Faces():
        solids = sew(shape)
        if solids:
            shape = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
            facts["repaired"] = "Separate surfaces were joined into a closed solid."
        else:
            facts["advice"] = "The surfaces have gaps. Export it as a solid from the original program."
    return shape, facts


def _step(path):
    try:
        shapes = cq.importers.importStep(str(path)).vals()
    except Exception:
        raise ImportProblem("This STEP file cannot be read.") from None
    return shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)


def signed_volume(points, faces):
    a, b, c = (points[faces[:, i]] for i in range(3))
    return float((a * np.cross(b, c)).sum() / 6)


def inside(points, faces, at):
    """Winding number: how often a closed surface wraps around a point."""
    a, b, c = (points[faces[:, i]] - at for i in range(3))
    la, lb, lc = (np.linalg.norm(v, axis=1) for v in (a, b, c))
    angle = np.arctan2((a * np.cross(b, c)).sum(1), la * lb * lc + (a * b).sum(1) * lc + (b * c).sum(1) * la + (c * a).sum(1) * lb)
    return abs(angle.sum() / (2 * np.pi)) > 0.5


def mesh_shells(points, faces):
    """The closed shell each triangle belongs to, or None when the mesh is open.

    Parts that touch share edges, so an edge can have four or more triangles.
    There, each triangle is paired with the one that encloses the same material.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    half = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    owner, forward = np.repeat(np.arange(len(faces)), 3), half[:, 0] < half[:, 1]
    third = faces[:, [2, 0, 1]].ravel()
    low, high = half.min(1), half.max(1)
    order = np.lexsort((forward, high, low))
    starts = np.flatnonzero(np.r_[True, (np.diff(low[order]) != 0) | (np.diff(high[order]) != 0)])
    counts = np.diff(np.r_[starts, len(order)])
    if (counts % 2).any() or (np.add.reduceat(forward[order].astype(int), starts) * 2 != counts).any():
        return None
    simple = starts[counts == 2]
    pairs = [np.c_[owner[order[simple]], owner[order[simple + 1]]]]
    for start, count in zip(starts[counts > 2], counts[counts > 2]):
        rows = order[start:start + count]
        base = points[low[rows[0]]]
        axis = points[high[rows[0]]] - base
        axis = axis / np.linalg.norm(axis)
        e1 = np.cross(axis, np.eye(3)[np.abs(axis).argmin()])
        e1 /= np.linalg.norm(e1)
        e2, arm = np.cross(axis, e1), points[third[rows]] - base
        angle = np.arctan2(arm @ e2, arm @ e1)
        back, front = rows[:count // 2], rows[count // 2:]
        turn = (angle[count // 2:, None] - angle[None, :count // 2]) % (2 * np.pi)
        turn[turn < 1e-4] = 2 * np.pi  # two parts lying against each other
        pairs.append(np.c_[owner[front], owner[back[turn.argmin(1)]]])
    pairs = np.concatenate(pairs)
    links = coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(faces),) * 2)
    return connected_components(links, directed=False)[1]


def load_mesh(path):
    import tempfile

    import trimesh
    from OCP.StlAPI import StlAPI_Reader
    from OCP.TopoDS import TopoDS_Shape

    try:
        if path.suffix.lower() == ".3mf":
            import threemf
            mesh = trimesh.Trimesh(*threemf.read(path), process=False)
        else:
            mesh = trimesh.load(str(path), force="mesh")
            if path.suffix.lower() == ".glb":
                mesh.apply_scale(1000)  # glTF is defined in metres
    except Exception as exc:
        raise ImportProblem(f"This mesh file cannot be read ({type(exc).__name__}).") from None
    if not len(mesh.faces):
        raise ImportProblem("This mesh file has no triangles.")
    mesh.merge_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    if len(mesh.faces) > MAX_TRIANGLES:
        raise ImportProblem(f"This mesh has {len(mesh.faces)} triangles. The limit for editing is {MAX_TRIANGLES}. "
                            "Reduce the mesh, or use a STEP file.")
    points, faces = np.asarray(mesh.vertices, float), np.asarray(mesh.faces)
    label = mesh_shells(points, faces)
    if label is None:
        raise ImportProblem("This mesh has holes or flipped triangles, so it is not a closed solid. Repair it, or use a STEP file.")
    parts, voids, tolerance = [], [], 1e-4 * max(1.0, float(mesh.scale) / 100)
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "mesh.stl"
        shells = [faces[label == n] for n in range(label.max() + 1)]
        sizes = [signed_volume(points, shell) for shell in shells]
        if len(shells) > 1 and max(sizes) <= 0 or len(shells) == 1 and sizes[0] < 0:  # the whole file is inside out
            shells, sizes = [shell[:, ::-1] for shell in shells], [-size for size in sizes]
        for shell, size in zip(shells, sizes):
            trimesh.Trimesh(points, shell, process=False).export(file)
            raw = TopoDS_Shape()
            if not StlAPI_Reader().Read(raw, str(file)):
                raise ImportProblem("This mesh cannot be turned into a solid.")
            solids = sew(cq.Shape.cast(raw), tolerance)
            if len(solids) != 1:
                raise ImportProblem("This mesh cannot be turned into a closed solid.")
            (parts if size > 0 else voids).append([solids[0], abs(size), shell])
    for solid, _, shell in voids:  # a closed space inside a part
        around = [p for p in parts if inside(points, p[2], points[shell[0]].mean(0))]
        if not around:
            raise ImportProblem("This mesh has a part that is inside out. Repair it, or use a STEP file.")
        outer = min(around, key=lambda p: p[1])
        outer[0] = outer[0].cut(solid)
    from feature_engine import tidy, volume
    solids = [tidy(p[0])[0] for p in parts]
    shape, expected = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids), sum(sizes)
    if abs(volume(shape) - expected) > 1e-3 * expected:
        raise ImportProblem("The solid made from this mesh does not match the mesh.")
    return shape, {"format": path.suffix[1:].upper(), "source": "mesh", "triangles": int(len(mesh.faces)),
                   "advice": "Mesh files without units are read as millimetres; change Scale if needed. "
                             "Round surfaces stay as flat facets."}


def dxf_wires(path, layer="", scale=1):
    import ezdxf

    try:
        document = ezdxf.readfile(str(path))
    except Exception:
        raise ImportProblem("This DXF file cannot be read.") from None
    unit = {1: 25.4, 2: 304.8, 4: 1, 5: 10, 6: 1000}.get(document.header.get("$INSUNITS", 4), 1)
    layers = [layer] if layer else []
    try:
        faces = cq.importers.importDXF(str(path), tol=1e-3, include=layers).faces().vals()
    except Exception:
        raise ImportProblem("This DXF has no closed outline" + (f" on layer {layer}." if layer else ".")) from None
    if not faces:
        raise ImportProblem("This DXF has no closed outline.")
    wires = [w for face in faces for w in (face.outerWire(), *face.innerWires())]
    factor = unit * scale
    return [w.scale(factor) if factor != 1 else w for w in wires]


def inspect_file(path):
    """What is in an uploaded file, before it becomes part of a design."""
    path, kind = Path(path), kind_of(path.name)
    if kind in ("solid", "mesh"):
        from feature_engine import volume
        shape, facts = load_shape(path)
        solids = []
        for index, solid in enumerate(shape.Solids(), 1):
            box = solid.BoundingBox()
            solids.append({"index": index, "volumeMm3": volume(solid), "faces": len(solid.Faces()),
                           "valid": solid.isValid(), "size": [box.xlen, box.ylen, box.zlen],
                           "bounds": [box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax]})
        names = _step_names(path) if path.suffix.lower() in (".step", ".stp") else []
        if len(names) == len(solids):
            for item, name in zip(solids, names):
                item["name"] = name
        return {"kind": kind, **facts, "solids": solids, "usable": bool(solids)}
    if kind == "dxf":
        import ezdxf
        document = ezdxf.readfile(str(path))
        space, counts = document.modelspace(), {}
        for entity in space:
            counts[entity.dxftype()] = counts.get(entity.dxftype(), 0) + 1
        dims = [d.dxf.get("actual_measurement") or measured(d) for d in space.query("DIMENSION")]
        text = [t.plain_text() if t.dxftype() == "MTEXT" else t.dxf.text for t in space.query("TEXT MTEXT")]
        try:
            outlines = len(dxf_wires(path))
        except ImportProblem:
            outlines = 0
        return {"kind": "dxf", "entities": counts, "layers": sorted(layer.dxf.name for layer in document.layers),
                "outlines": outlines, "dimensions": [round(d, 4) for d in dims if d][:200],
                "text": [t for t in text if t.strip()][:200], "usable": bool(outlines or text or dims)}
    if kind == "pdf":
        try:
            from pypdf import PdfReader
            from pypdf.errors import PyPdfError
        except ImportError:
            raise ImportProblem("Reading PDF drawings is not installed on this server.") from None
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ImportProblem("This PDF is protected with a password. Save a copy without a password and upload that.")
            pages = [page.extract_text() or "" for page in reader.pages[:50]]
        except (PyPdfError, ImportError, KeyError, TypeError, AttributeError, RecursionError):
            raise ImportProblem("This PDF is damaged or protected and cannot be read. Export it again and upload the new file.") from None
        found = any(p.strip() for p in pages)
        return {"kind": "pdf", "pages": len(reader.pages), "text": pages, "usable": found,
                "advice": None if found else "This PDF is a scan with no readable text. Upload it as an image instead."}
    from PIL import Image
    with Image.open(path) as picture:
        return {"kind": "image", "width": picture.width, "height": picture.height, "usable": True}


def measured(dimension):
    try:
        value = dimension.get_measurement()
        return value if isinstance(value, (int, float)) else None
    except Exception:
        return None


def _step_names(path):
    """Part names in the order OCCT reports solids; empty when they cannot be matched."""
    try:
        assembly = cq.Assembly.importStep(str(path))
        names = []
        for shape, name, _, _ in assembly:
            names += [name.split("/")[-1]] * len(shape.Solids())
        return names
    except Exception:
        return []


# ---- meshes ---------------------------------------------------------------
def triangulate(shape, deflection=None, angle=0.3):
    """Per-face triangles with an absolute tolerance in mm.

    Returns (vertices, triangles, face_ranges). CadQuery's own tessellate() uses
    a relative tolerance, which gave nearly 3% volume error on a large wing.
    """
    import numpy as np

    box = shape.BoundingBox()
    deflection = deflection or min(0.2, max(0.005, box.DiagonalLength / 3000))
    copy = shape.copy()
    BRepMesh_IncrementalMesh(copy.wrapped, deflection, False, angle, True)
    vertices, triangles, ranges, offset, count = [], [], [], 0, 0
    for face in copy.Faces():
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face.wrapped, location)
        if poly is None:
            ranges.append((count, 0))
            continue
        move = location.Transformation()
        points = [poly.Node(i + 1).Transformed(move) for i in range(poly.NbNodes())]
        vertices += [(p.X(), p.Y(), p.Z()) for p in points]
        flip = face.wrapped.Orientation() == TopAbs_REVERSED
        for i in range(poly.NbTriangles()):
            a, b, c = poly.Triangle(i + 1).Get()
            triangles.append((a - 1 + offset, (c if flip else b) - 1 + offset, (b if flip else c) - 1 + offset))
        ranges.append((count, poly.NbTriangles()))
        offset, count = offset + len(points), count + poly.NbTriangles()
    if count > 2_000_000:
        raise ValueError("This model needs more than 2 million triangles.")
    return np.array(vertices, float), np.array(triangles, int), ranges


def mesh_volume(vertices, triangles):
    import numpy as np
    a, b, c = (vertices[triangles[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)


# ---- recognition ----------------------------------------------------------
def recognise(body):
    """Name the holes and rounds of any solid, including imported ones."""
    from topology import describe, dot, hollow

    groups, rounds = {}, {}
    for index, (face, info) in enumerate(zip(body.faces, body.infos)):
        if info["kind"] == "cylinder" and hollow(face, info):
            groups.setdefault(info["signature"], []).append(index)
        elif info["kind"] in ("cylinder", "torus") and info.get("radius"):
            rounds.setdefault(round(info["radius"], 3), []).append(index)
    solids = body.shape.Solids()

    def solid_at(point):
        for solid in solids:
            state = BRepClass3d_SolidClassifier(solid.wrapped, gp_Pnt(*point), 1e-6).State()
            if state in (TopAbs_IN, TopAbs_ON):
                return True
        return False

    holes = []
    for faces in groups.values():
        info = body.infos[faces[0]]
        wrap = sum(body.infos[i]["area"] for i in faces)
        along = [dot(v.toTuple(), info["axis"]) for i in faces for v in body.faces[i].Vertices()]
        low, high = min(along), max(along)
        if wrap < 0.9 * 2 * math.pi * info["radius"] * (high - low):
            continue  # an inside corner, not a full round hole
        ends = [solid_at([o + t * a for o, a in zip(info["origin"], info["axis"])]) for t in (low - 0.05, high + 0.05)]
        middle = [o + (low + high) / 2 * a for o, a in zip(info["origin"], info["axis"])]
        holes.append({"diameterMm": 2 * info["radius"], "depthMm": high - low, "through": not any(ends),
                      "axis": list(info["axis"]), "center": middle, "ref": describe(body, "face", faces[0])})
    holes.sort(key=lambda h: (-h["diameterMm"], h["center"]))
    return {"holes": holes[:500], "rounds": [{"radiusMm": r, "faces": len(f)} for r, f in sorted(rounds.items())]}


# ---- export ---------------------------------------------------------------
def export(parts, output, formats, name="design", flats=None):
    """parts: [{id, name, shape, color}]. Returns one checked record per file.

    A format that cannot be made gives a record without a name that says why; the other files are kept.
    """
    from feature_engine import heal, volume
    from steps import write_brep

    output, records = Path(output), []
    parts = [{**p, "shape": heal(p["shape"])} for p in parts]
    whole = cq.Compound.makeCompound([s for p in parts for s in p["shape"].Solids()])
    expected = {"solids": len(whole.Solids()), "volumeMm3": volume(whole)}

    def record(path, fmt, reopened=None, mesh=None, closed=True, note=None):
        entry = {"name": path.name, "format": fmt, "bytes": path.stat().st_size}
        if reopened is not None:
            found = {"solids": len(reopened.Solids()), "volumeMm3": volume(reopened)}
            entry["checked"] = {"expected": expected, "found": found}
            entry["ok"] = found["solids"] == expected["solids"] and \
                abs(found["volumeMm3"] - expected["volumeMm3"]) <= 1e-5 * expected["volumeMm3"]
        elif mesh is not None:
            entry["checked"] = {"expected": expected, "found": {"volumeMm3": abs(mesh.volume),
                                                               "watertight": closed}}
            entry["ok"] = closed and \
                abs(abs(mesh.volume) - expected["volumeMm3"]) <= 0.01 * expected["volumeMm3"]
        else:
            entry["ok"], entry["checked"] = True, None
        if note:
            entry["note"] = note
        records.append(entry)

    def make(fmt):
        if fmt in ("step", "step242"):
            path = output / (f"{name}.step" if fmt == "step" else f"{name}-ap242.step")
            Interface_Static.SetCVal_s("write.step.schema", "AP214IS" if fmt == "step" else "AP242DIS")
            title = name
            while title in {p["id"] for p in parts}:  # a project may be called the same as one of its parts
                title += "-assembly"
            assembly = cq.Assembly(name=title)
            for part in parts:
                assembly.add(part["shape"], name=part["id"], color=cq.Color(part.get("color") or "#b9c4ad"))
            assembly.export(str(path), exportType="STEP")
            record(path, fmt, reopened=_step(path))
        elif fmt == "iges":
            path = output / f"{name}.igs"
            writer = IGESControl_Writer("MM", 1)
            for part in parts:
                writer.AddShape(part["shape"].wrapped)
            writer.ComputeModel()
            if not writer.Write(str(path)):
                raise ValueError("The IGES file could not be written.")
            record(path, fmt, reopened=load_shape(path)[0])
        elif fmt == "brep":
            path = output / f"{name}.brep"
            write_brep(whole, path)
            record(path, fmt, reopened=load_shape(path)[0])
        elif fmt in ("stl", "3mf", "obj", "glb"):
            import threemf
            import trimesh
            path, scene, closed = output / f"{name}.{fmt}", trimesh.Scene(), True
            for part in parts:
                v, t, _ = triangulate(part["shape"], 0.05)
                mesh = trimesh.Trimesh(v, t, process=False)
                mesh.merge_vertices()
                closed = closed and bool(mesh.is_watertight)  # parts may touch, so each is tested alone
                if fmt == "glb":
                    mesh.apply_scale(0.001)  # glTF is defined in metres
                scene.add_geometry(mesh, geom_name=part["id"], node_name=part["id"])
            joined = trimesh.util.concatenate(list(scene.geometry.values()))
            if fmt == "3mf":
                threemf.write(path, [(k, g.vertices, g.faces) for k, g in scene.geometry.items()])
                again = trimesh.Trimesh(*threemf.read(path), process=False)
            else:
                (joined if fmt in ("stl", "obj") else scene).export(str(path))
                again = trimesh.load(str(path), force="mesh")
            again.merge_vertices()
            if fmt == "glb":
                again.apply_scale(1000)
            record(path, fmt, mesh=again, closed=closed)
        elif fmt == "flat_dxf":
            if not flats:
                raise ValueError("This design has no bent sheet, so there is no flat pattern.")
            for fid, flat in flats.items():
                path = output / f"{name}-{fid}-flat.dxf"
                flat_dxf(flat, path)
                record(path, fmt, note=f"Blank {flat['length']:.2f} x {flat['width']:.2f} mm, K factor {flat['kFactor']:g}")
        elif fmt == "views_dxf":
            path = output / f"{name}-views.dxf"
            views_dxf(whole, path)
            record(path, fmt, note="Front, top and right views at 1:1. Dimensions are the overall sizes.")
        else:
            raise ValueError(f"Unknown export format: {fmt}")

    for fmt in formats:
        before = len(records)
        try:
            make(fmt)
        except Exception as error:  # the CAD library has its own error types
            for entry in records[before:]:
                (output / entry["name"]).unlink(missing_ok=True)
            reason = str(error) if isinstance(error, ValueError) else f"This file could not be made ({type(error).__name__})."
            records[before:] = [{"name": None, "format": fmt, "bytes": 0, "ok": False, "checked": None, "note": reason[:500]}]
    if records and not any(r["name"] for r in records):
        raise ValueError(" ".join(dict.fromkeys(r["note"] for r in records)))
    return records


def flat_dxf(flat, path):
    import ezdxf
    document = ezdxf.new("R2010", setup=True)
    document.header["$INSUNITS"] = 4
    document.layers.add("CUT", color=7)
    document.layers.add("BEND_UP", color=5, linetype="DASHED")
    document.layers.add("BEND_DOWN", color=1, linetype="DASHED")
    space, length, width = document.modelspace(), flat["length"], flat["width"]
    space.add_lwpolyline([(0, 0), (length, 0), (length, width), (0, width)], close=True, dxfattribs={"layer": "CUT"})
    for bend in flat["bends"]:
        layer = "BEND_UP" if bend["direction"] == "up" else "BEND_DOWN"
        space.add_line((bend["at"], 0), (bend["at"], width), dxfattribs={"layer": layer})
        space.add_text(f"{abs(bend['angle']):g} deg R{bend['radius']:g}", height=2.5,
                       dxfattribs={"layer": layer}).set_placement((bend["at"] + 1, 2), align=ezdxf.enums.TextEntityAlignment.LEFT)
    document.saveas(path)


def views_dxf(shape, path):
    import ezdxf
    from OCP.gp import gp_Ax2, gp_Dir
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    from OCP.BRepLib import BRepLib

    document = ezdxf.new("R2010", setup=True)
    document.header["$INSUNITS"] = 4
    document.layers.add("VISIBLE", color=7)
    document.layers.add("HIDDEN", color=8, linetype="DASHED")
    document.layers.add("DIM", color=3)
    space, box = document.modelspace(), shape.BoundingBox()
    gap = 0.25 * box.DiagonalLength + 10
    # third-angle layout: top above front, right view beside it
    views = [("FRONT", (0, -1, 0), (1, 0, 0), (0, 0), (box.xlen, box.zlen)),
             ("TOP", (0, 0, 1), (1, 0, 0), (0, box.zlen + gap), (box.xlen, box.ylen)),
             ("RIGHT", (1, 0, 0), (0, 1, 0), (box.xlen + gap, 0), (box.ylen, box.zlen))]
    for label, eye, right, at, size in views:
        hlr = HLRBRep_Algo()
        hlr.Add(shape.wrapped)
        hlr.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*eye), gp_Dir(*right))))
        hlr.Update()
        hlr.Hide()
        found, extent = HLRBRep_HLRToShape(hlr), []
        for layer, compounds in (("VISIBLE", (found.VCompound(), found.OutLineVCompound(), found.Rg1LineVCompound())),
                                 ("HIDDEN", (found.HCompound(), found.OutLineHCompound()))):
            for compound in compounds:
                if compound is None or compound.IsNull():
                    continue
                BRepLib.BuildCurves3d_s(compound)
                for edge in cq.Shape.cast(compound).Edges():
                    steps = 1 if edge.geomType() == "LINE" else 24
                    extent.append((layer, [edge.positionAt(i / steps).toTuple()[:2] for i in range(steps + 1)]))
        if not extent:
            continue
        x0 = min(p[0] for _, line in extent for p in line)
        y0 = min(p[1] for _, line in extent for p in line)
        for layer, line in extent:
            space.add_lwpolyline([(x - x0 + at[0], y - y0 + at[1]) for x, y in line], dxfattribs={"layer": layer})
        w, h = size
        space.add_linear_dim(base=(at[0], at[1] - gap / 4), p1=at, p2=(at[0] + w, at[1]), dxfattribs={"layer": "DIM"}).render()
        space.add_linear_dim(base=(at[0] - gap / 4, at[1]), p1=at, p2=(at[0], at[1] + h), angle=90,
                             dxfattribs={"layer": "DIM"}).render()
        space.add_text(label, height=max(2.5, gap / 15), dxfattribs={"layer": "DIM"}).set_placement((at[0], at[1] + h + gap / 12))
    document.saveas(path)
