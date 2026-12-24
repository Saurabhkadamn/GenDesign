"""One definition of every modelling feature.

The engine, API validation, AI tools and web forms all read this catalog. Run
``python feature_catalog.py`` to refresh the JSON copy shipped with the API.
"""

from __future__ import annotations

import json
from pathlib import Path

OPERATION = ("choice", "Result", {"choices": ["new", "join", "cut", "intersect"], "default": "join",
             "help": "new makes a separate body; the others change the target body."})
BODY = ("body", "Target body", {"help": "Leave empty when the design has one body."})


def f(kind, label, required=False, **extra):
    return (kind, label, {"required": required, **extra})


FEATURES = {
    "sketch": ("Sketch", "Sketch", "2D profile on a base plane or a flat face. It makes no solid by itself.", {
        "plane": f("choice", "Plane", choices=["XY", "XZ", "YZ"], default="XY"),
        "face": f("ref", "Or on this face", target="face"),
        "offset": f("length", "Offset from plane", default=0),
        "origin": f("choice", "Origin on face", choices=["center", "world"], default="center"),
        "profiles": f("profiles", "Shapes", True, help="Closed shapes. A shape inside another becomes a hole.")}),
    "extrude": ("Extrude", "Solid", "Push a sketch into a solid, or cut with it.", {
        "sketch": f("feature", "Sketch", True, of=["sketch"]),
        "distance": f("length", "Distance", default=10), "distance2": f("length", "Second side", default=0),
        "symmetric": f("bool", "Both sides equally", default=False),
        "through_all": f("bool", "Through everything", default=False),
        "reverse": f("bool", "Reverse direction", default=False),
        "taper": f("angle", "Draft angle", default=0), "operation": OPERATION, "body": BODY}),
    "revolve": ("Revolve", "Solid", "Turn a sketch around an axis lying in its plane.", {
        "sketch": f("feature", "Sketch", True, of=["sketch"]),
        "axis_start": f("point2", "Axis point 1", default=[0, 0]),
        "axis_end": f("point2", "Axis point 2", default=[0, 1]),
        "angle": f("angle", "Angle", default=360), "operation": OPERATION, "body": BODY}),
    "sweep": ("Sweep", "Solid", "Move a sketch along a path.", {
        "sketch": f("feature", "Sketch", True, of=["sketch"]),
        "path": f("points3", "Path points", True, help="World X, Y, Z points; the first is at the sketch."),
        "smooth": f("bool", "Smooth curve", default=False),
        "bend_radius": f("length", "Corner radius", default=0), "operation": OPERATION, "body": BODY}),
    "loft": ("Loft", "Solid", "Blend between two or more sketches.", {
        "sketches": f("features", "Sketches in order", True, of=["sketch"]),
        "ruled": f("bool", "Straight sides", default=False), "operation": OPERATION, "body": BODY}),
    "box": ("Block", "Solid", "Rectangular block.", {
        "length": f("length", "Length X", True), "width": f("length", "Width Y", True),
        "height": f("length", "Height Z", True), "position": f("point3", "Base centre", default=[0, 0, 0],
                      help="The block stands on this point: Z is its bottom, not its middle. Not centred: its lowest corner."),
        "centered": f("bool", "Centre on X and Y", default=True), "operation": OPERATION, "body": BODY}),
    "cylinder": ("Cylinder", "Solid", "Round bar, boss, bore or tube.", {
        "diameter": f("length", "Diameter", True), "height": f("length", "Height", True),
        "inner_diameter": f("length", "Inner diameter", default=0),
        "top_diameter": f("length", "Top diameter (cone)", default=None),
        "position": f("point3", "Base centre", default=[0, 0, 0]),
        "direction": f("vector", "Direction", default=[0, 0, 1]), "operation": OPERATION, "body": BODY}),
    "sphere": ("Sphere", "Solid", "Ball.", {
        "diameter": f("length", "Diameter", True), "position": f("point3", "Centre", default=[0, 0, 0]),
        "operation": OPERATION, "body": BODY}),
    "torus": ("Ring", "Solid", "Round ring, O-ring or groove tool.", {
        "diameter": f("length", "Ring centre diameter", True), "section": f("length", "Section diameter", True),
        "position": f("point3", "Centre", default=[0, 0, 0]),
        "direction": f("vector", "Axis", default=[0, 0, 1]), "operation": OPERATION, "body": BODY}),
    "gear": ("Gear", "Solid", "Involute spur or helical gear.", {
        "module": f("length", "Module", True), "teeth": f("count", "Teeth", True),
        "width": f("length", "Face width", True), "bore": f("length", "Bore", default=0),
        "pressure_angle": f("angle", "Pressure angle", default=20),
        "helix_angle": f("angle", "Helix angle", default=0),
        "profile_shift": f("number", "Profile shift", default=0),
        "backlash": f("length", "Tooth thinning", default=0),
        "position": f("point3", "Base centre", default=[0, 0, 0]),
        "rotation": f("angle", "Rotate about axis", default=0), "operation": OPERATION, "body": BODY}),
    "bent_sheet": ("Bent sheet", "Sheet metal", "Folded sheet with a computed flat pattern.", {
        "segments": f("segments", "Straight parts and bends", True,
                      help="Each part: length, then the bend angle after it (negative bends the other way)."),
        "thickness": f("length", "Thickness", True), "inside_radius": f("length", "Inside bend radius", True),
        "width": f("length", "Width", True), "k_factor": f("number", "K factor", default=0.44),
        "dimensions": f("choice", "Lengths are", choices=["outside", "flat"], default="outside"),
        "position": f("point3", "Start point", default=[0, 0, 0]), "operation": OPERATION, "body": BODY}),
    "hole": ("Hole", "Machining", "Drilled, tapped, counterbored or countersunk holes on a face.", {
        "face": f("ref", "Face", True, target="face"),
        "positions": f("points2", "Positions on face", default=[[0, 0]]),
        "origin": f("choice", "Measure from", choices=["center", "world"], default="center"),
        "size": f("choice", "Standard size", default="custom", choices=["custom", "M2", "M2.5", "M3", "M4", "M5",
                  "M6", "M8", "M10", "M12", "M16", "M20", "M24", "M30"]),
        "fit": f("choice", "Standard size is for", choices=["clearance", "tapped"], default="clearance"),
        "diameter": f("length", "Diameter", default=None), "depth": f("length", "Depth", default=None,
                      help="Empty drills through everything."),
        "style": f("choice", "Head", choices=["plain", "counterbore", "countersink"], default="plain"),
        "head_diameter": f("length", "Head diameter", default=None),
        "head_depth": f("length", "Counterbore depth", default=None),
        "drill_point": f("bool", "118 degree drill point", default=False), "body": BODY}),
    "fillet": ("Fillet", "Machining", "Round edges.", {
        "edges": f("refs", "Edges", True, target="edge"), "radius": f("length", "Radius", True), "body": BODY}),
    "chamfer": ("Chamfer", "Machining", "Bevel edges.", {
        "edges": f("refs", "Edges", True, target="edge"), "distance": f("length", "Distance", True),
        "distance2": f("length", "Second distance", default=None), "body": BODY}),
    "shell": ("Shell", "Machining", "Hollow a solid, leaving chosen faces open.", {
        "open_faces": f("refs", "Open faces", target="face", default=[]),
        "thickness": f("length", "Wall thickness", True), "body": BODY}),
    "draft": ("Draft", "Machining", "Tilt faces so a moulded or cast part releases.", {
        "faces": f("refs", "Faces", True, target="face"), "angle": f("angle", "Angle", True),
        "neutral_face": f("ref", "Fixed face", True, target="face"), "body": BODY}),
    "push_pull": ("Push or pull face", "Direct edit", "Move a flat face in or out. Works on imported parts.", {
        "face": f("ref", "Face", True, target="face"),
        "distance": f("length", "Distance", True, help="Positive adds material, negative removes it."), "body": BODY}),
    "remove_faces": ("Remove faces", "Direct edit", "Delete holes, rounds or pockets and heal the solid.", {
        "faces": f("refs", "Faces", True, target="face"), "body": BODY}),
    "resize_hole": ("Resize hole", "Direct edit", "Change the diameter of round holes, including imported ones.", {
        "faces": f("refs", "Hole walls", True, target="face"),
        "diameter": f("length", "New diameter", True), "body": BODY}),
    "linear_pattern": ("Linear pattern", "Pattern", "Repeat features in a row or grid.", {
        "features": f("features", "Features", True), "direction": f("vector", "Direction", default=[1, 0, 0]),
        "spacing": f("length", "Spacing", True), "count": f("count", "Count", True),
        "direction2": f("vector", "Second direction", default=[0, 1, 0]),
        "spacing2": f("length", "Second spacing", default=0), "count2": f("count", "Second count", default=1)}),
    "circular_pattern": ("Circular pattern", "Pattern", "Repeat features around an axis.", {
        "features": f("features", "Features", True), "center": f("point3", "Axis point", default=[0, 0, 0]),
        "axis": f("vector", "Axis", default=[0, 0, 1]), "count": f("count", "Count", True),
        "angle": f("angle", "Total angle", default=360)}),
    "mirror": ("Mirror", "Pattern", "Mirror features across a plane.", {
        "features": f("features", "Features", True), "plane": f("choice", "Plane", choices=["XY", "XZ", "YZ"],
                      default="YZ"), "offset": f("length", "Plane offset", default=0)}),
    "combine": ("Combine bodies", "Body", "Join, cut or intersect whole bodies.", {
        "body": f("body", "Target body", True), "tools": f("bodies", "Tool bodies", True),
        "operation": f("choice", "Result", choices=["join", "cut", "intersect"], default="join"),
        "keep_tools": f("bool", "Keep tool bodies", default=False)}),
    "move_body": ("Move body", "Body", "Move or turn a body, or make a moved copy.", {
        "body": f("body", "Body", True), "position": f("point3", "Move by", default=[0, 0, 0]),
        "rotation": f("point3", "Turn X, Y, Z", default=[0, 0, 0]), "copy": f("bool", "Make a copy", default=False)}),
    "import": ("Imported geometry", "Import", "Existing design used as a starting body.", {
        "file": f("file", "File", True), "scale": f("number", "Scale", default=1),
        "body_index": f("count", "Solid number", default=None, help="Empty takes the whole file."),
        "operation": OPERATION, "body": BODY}),
    "code": ("Custom shape", "Advanced", "CadQuery code for a shape the other features cannot make.", {
        "source": f("code", "build(p, body) function", True), "operation": OPERATION, "body": BODY}),
}

PROFILES = {
    "rectangle": {"x": 0, "y": 0, "width": None, "height": None, "angle": 0, "corner": 0},
    "circle": {"x": 0, "y": 0, "diameter": None},
    "ellipse": {"x": 0, "y": 0, "width": None, "height": None, "angle": 0},
    "slot": {"x": 0, "y": 0, "length": None, "width": None, "angle": 0},
    "polygon": {"x": 0, "y": 0, "diameter": None, "sides": 6, "angle": 0},
    "polyline": {"points": None},
    "path": {"start": None, "segments": None},
    "airfoil": {"x": 0, "y": 0, "code": "2412", "chord": None, "angle": 0},
    "constrained": {"points": None, "lines": {}, "circles": {}, "arcs": {}, "constraints": [], "loops": None},
    "dxf": {"file": None, "layer": "", "scale": 1},
}

# Typical room-temperature values from general engineering references. They help
# early sizing; a release calculation needs the supplier's certified values.
MATERIALS = {
    "steel_s235": ("Steel S235", 7850, 210000, 0.30, 235, 360, 50, 12.0, 480),
    "steel_s355": ("Steel S355", 7850, 210000, 0.30, 355, 470, 50, 12.0, 480),
    "steel_c45": ("Steel C45 / 1045 normalised", 7850, 206000, 0.29, 340, 620, 49, 11.5, 486),
    "steel_42crmo4": ("Steel 42CrMo4 / 4140 QT", 7850, 210000, 0.29, 650, 900, 42, 12.3, 473),
    "stainless_304": ("Stainless 304 / 1.4301", 8000, 193000, 0.29, 215, 505, 16.2, 17.3, 500),
    "stainless_316": ("Stainless 316 / 1.4401", 8000, 193000, 0.27, 205, 515, 16.3, 16.0, 500),
    "aluminium_6061_t6": ("Aluminium 6061-T6", 2700, 68900, 0.33, 276, 310, 167, 23.6, 896),
    "aluminium_7075_t6": ("Aluminium 7075-T6", 2810, 71700, 0.33, 503, 572, 130, 23.4, 960),
    "aluminium_a356_t6": ("Cast aluminium A356-T6", 2680, 72400, 0.33, 165, 234, 151, 21.5, 963),
    "iron_gjl250": ("Grey cast iron GJL-250", 7200, 110000, 0.26, None, 250, 48, 11.7, 460),
    "iron_gjs400": ("Ductile iron GJS-400-15", 7100, 169000, 0.275, 250, 400, 36, 12.5, 515),
    "titanium_6al4v": ("Titanium Ti-6Al-4V", 4430, 113800, 0.342, 880, 950, 6.7, 8.6, 526),
    "brass_cz121": ("Brass CW614N", 8470, 97000, 0.31, 200, 360, 123, 20.9, 380),
    "copper": ("Copper C101", 8940, 117000, 0.34, 69, 220, 391, 17.0, 385),
    "abs": ("ABS", 1040, 2200, 0.35, 40, 43, 0.17, 90.0, 1400),
    "pa66_gf30": ("PA66 30% glass, dry", 1370, 9500, 0.35, 170, 185, 0.35, 30.0, 1500),
    "pom": ("POM acetal", 1410, 2900, 0.35, 65, 67, 0.31, 110.0, 1470),
    "peek": ("PEEK", 1300, 3700, 0.38, 97, 100, 0.25, 47.0, 1340),
}
MATERIAL_FIELDS = ("name", "densityKgM3", "youngMPa", "poisson", "yieldMPa", "ultimateMPa",
                   "conductivityWmK", "expansionPerK6", "specificHeatJkgK")


def catalog():
    return {
        "schemaVersion": 1,
        "features": {key: {"label": label, "group": group, "help": text,
                           "fields": {name: {"type": kind, "label": title, **extra}
                                      for name, (kind, title, extra) in fields.items()}}
                     for key, (label, group, text, fields) in FEATURES.items()},
        "profiles": PROFILES,
        "materials": {key: dict(zip(MATERIAL_FIELDS, row)) for key, row in MATERIALS.items()},
        "materialNote": "Typical room-temperature values for early sizing. Confirm with supplier data before release.",
    }


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[2] / "apps/api/forma_api/studio/feature_catalog.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(catalog(), indent=1) + "\n", encoding="utf-8", newline="\n")
    print(target)
