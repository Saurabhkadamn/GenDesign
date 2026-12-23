"""Small 3MF reader and writer (core specification: meshes, components, transforms)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile

import numpy as np

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
LIMIT = 200 * 1024 * 1024


def write(path, meshes):
    """meshes: [(name, vertices, triangles)] in millimetres."""
    ET.register_namespace("", CORE)
    model = ET.Element(f"{{{CORE}}}model", {"unit": "millimeter"})
    resources = ET.SubElement(model, f"{{{CORE}}}resources")
    build = ET.SubElement(model, f"{{{CORE}}}build")
    for number, (name, vertices, triangles) in enumerate(meshes, 1):
        item = ET.SubElement(resources, f"{{{CORE}}}object", {"id": str(number), "type": "model", "name": name})
        mesh = ET.SubElement(item, f"{{{CORE}}}mesh")
        points = ET.SubElement(mesh, f"{{{CORE}}}vertices")
        for x, y, z in vertices:
            ET.SubElement(points, f"{{{CORE}}}vertex", {"x": f"{x:.6f}", "y": f"{y:.6f}", "z": f"{z:.6f}"})
        faces = ET.SubElement(mesh, f"{{{CORE}}}triangles")
        for a, b, c in triangles:
            ET.SubElement(faces, f"{{{CORE}}}triangle", {"v1": str(a), "v2": str(b), "v3": str(c)})
        ET.SubElement(build, f"{{{CORE}}}item", {"objectid": str(number)})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.'
                         'openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/'
                         'vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/'
                         'vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        archive.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
                         'openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="r0" '
                         'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        archive.writestr("3D/3dmodel.model", ET.tostring(model, encoding="utf-8", xml_declaration=True))


def _matrix(text):
    matrix = np.eye(4)
    if text:
        matrix[:3] = np.array([float(v) for v in text.split()]).reshape(4, 3).T
    return matrix


def read(path):
    """Returns one (vertices, triangles) pair in millimetres."""
    with zipfile.ZipFile(path) as archive:
        name = next((n for n in archive.namelist() if n.lower().endswith(".model")), None)
        if name is None or archive.getinfo(name).file_size > LIMIT:
            raise ValueError("not a readable 3MF file")
        root = ET.fromstring(archive.read(name))
    space = root.tag.split("}")[0] + "}"
    scale = UNITS.get(root.get("unit", "millimeter"), 1.0)
    objects = {o.get("id"): o for o in root.iter(space + "object")}
    vertices, triangles = [], []

    def place(identity, matrix, depth=0):
        if depth > 20 or identity not in objects:
            raise ValueError("3MF components are not valid")
        item = objects[identity]
        mesh = item.find(space + "mesh")
        if mesh is not None:
            points = np.array([[float(v.get(k)) for k in "xyz"] for v in mesh.iter(space + "vertex")])
            offset = sum(len(v) for v in vertices)
            vertices.append(points @ matrix[:3, :3].T + matrix[:3, 3])
            faces = np.array([[int(t.get(k)) for k in ("v1", "v2", "v3")] for t in mesh.iter(space + "triangle")])
            if np.linalg.det(matrix[:3, :3]) < 0:
                faces = faces[:, ::-1]
            triangles.append(faces + offset)
        for part in item.iter(space + "component"):
            place(part.get("objectid"), matrix @ _matrix(part.get("transform")), depth + 1)

    for item in root.iter(space + "item"):
        place(item.get("objectid"), _matrix(item.get("transform")))
    if not vertices:
        raise ValueError("no mesh in this 3MF file")
    return np.vstack(vertices) * scale, np.vstack(triangles)
