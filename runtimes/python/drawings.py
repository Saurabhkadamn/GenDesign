"""Trusted drawings from independently reopened STEP, with native OCCT geometry.

All measurements use B-reps. Display approximation applies only to non-linear
projected curves, never to dimension values or tolerance intent.
"""

from __future__ import annotations

import hashlib
import json
import math

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape

MAX_EDGES = 20000
MAX_POINTS = 150000
CURVE_DEFLECTION_MM = 0.01
SYMBOLS = {
    "flatness": "⏥",
    "straightness": "⏤",
    "circularity": "○",
    "cylindricity": "⌭",
    "parallelism": "∥",
    "perpendicularity": "⊥",
    "angularity": "∠",
    "position": "⌖",
    "profile_surface": "⌓",
    "profile_line": "⌒",
    "circular_runout": "↗",
    "total_runout": "⇗",
}
BASES = {
    "front": ([1, 0, 0], [0, 0, 1], [0, -1, 0]),
    "top": ([1, 0, 0], [0, 1, 0], [0, 0, 1]),
    "right": ([0, 1, 0], [0, 0, 1], [1, 0, 0]),
}


def unit(value):
    vector = np.array(value, dtype=float)
    norm = np.linalg.norm(vector)
    if vector.shape != (3,) or not np.isfinite(vector).all() or norm < 1e-12:
        raise ValueError("Invalid geometric direction")
    return vector / norm


def vec(point):
    return np.array([point.X(), point.Y(), point.Z()])


def feature_inventory(shape):
    features = []
    for face in shape.Faces():
        surface = BRepAdaptor_Surface(face.wrapped, True)
        kind = surface.GetType()
        if kind == GeomAbs_Plane:
            geometry = surface.Plane()
            direction = unit(vec(geometry.Axis().Direction()))
            origin = vec(geometry.Location())
            # The point closest to the part origin is independent of surface UV.
            origin = direction * np.dot(origin, direction)
            feature = {
                "kind": "plane",
                "origin": origin.tolist(),
                "direction": direction.tolist(),
            }
        elif kind == GeomAbs_Cylinder:
            geometry = surface.Cylinder()
            direction = unit(vec(geometry.Axis().Direction()))
            origin = vec(geometry.Location())
            origin -= direction * np.dot(origin, direction)
            feature = {
                "kind": "cylinder",
                "origin": origin.tolist(),
                "direction": direction.tolist(),
                "radiusMm": geometry.Radius(),
                "fullCircle": abs(surface.LastUParameter() - surface.FirstUParameter())
                >= 2 * math.pi - 1e-6,
            }
        else:
            continue
        # A real point on the trimmed face is used for annotation attachment.
        # The canonical origin above describes the infinite support geometry;
        # it can lie far outside the actual part and is not a leader endpoint.
        feature["surfacePoint"] = list(face.Edges()[0].startPoint().toTuple())
        feature["center"] = list(face.Center().toTuple())
        # Identity for selection within this revision. Regeneration resolves the
        # geometry query again; hashes/face indices are never persistent anchors.
        key = {
            k: ([round(n, 8) for n in v] if isinstance(v, list) else v)
            for k, v in feature.items()
        }
        feature["id"] = (
            "f_"
            + hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16]
        )
        if feature["kind"] == "cylinder":
            axis = np.array(feature["direction"])
            start = float(np.dot(vec(surface.Cylinder().Location()), axis))
            u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
            v = (surface.FirstVParameter() + surface.LastVParameter()) / 2
            point = vec(surface.Value(u, v))
            outward = point - axis * np.dot(point, axis) - np.array(feature["origin"])
            normal = np.array(face.normalAt(cq.Vector(*point)).toTuple())
            feature["sweep"] = surface.LastUParameter() - surface.FirstUParameter()
            feature["span"] = [start + surface.FirstVParameter(), start + surface.LastVParameter()]
            feature["middle"] = point.tolist()
            feature["hole"] = bool(np.dot(outward, normal) < 0)
        features.append(feature)
    for feature in features:
        try:
            resolve_reference(features, feature)
            feature["referenceStatus"] = "unique"
        except ValueError:
            feature["referenceStatus"] = "ambiguous"
    return features


def resolve_reference(features, reference):
    if reference.get("problem"):
        raise ValueError(reference["problem"])
    if reference.get("featureId"):  # the exact face is already known
        return next(f for f in features if f["id"] == reference["featureId"])
    direction = unit(reference["direction"])
    origin = np.array(reference["origin"], dtype=float)
    tolerance = reference.get("toleranceMm", 0.001)
    candidates = []
    for feature in features:
        if feature["kind"] != reference["kind"]:
            continue
        normal = unit(feature["direction"])
        if abs(np.dot(direction, normal)) < 1 - 1e-8:
            continue
        delta = origin - np.array(feature["origin"])
        distance = (
            abs(np.dot(delta, normal))
            if feature["kind"] == "plane"
            else np.linalg.norm(delta - normal * np.dot(delta, normal))
        )
        if distance <= tolerance:
            candidates.append(feature)
    if len(candidates) != 1:
        raise ValueError(
            "Referenced geometry is missing"
            if not candidates
            else "Referenced geometry is ambiguous"
        )
    return candidates[0]


def basis(spec):
    kind = spec["kind"]
    if kind == "isometric":
        normal = unit([1, -1, 1])
        horizontal = unit([1, 1, 0])
        vertical = np.cross(normal, horizontal)
        return horizontal, vertical, normal
    if kind == "section":
        kind = {"X": "right", "Y": "front", "Z": "top"}[spec.get("sectionAxis", "Y")]
    return tuple(np.array(value, dtype=float) for value in BASES[kind])


def clipped_section(shape, spec):
    """Keep the half behind the cutting plane as viewed, using native Boolean."""
    box = shape.BoundingBox()
    low = np.array([box.xmin, box.ymin, box.zmin]) - 1
    high = np.array([box.xmax, box.ymax, box.zmax]) + 1
    index = "XYZ".index(spec.get("sectionAxis", "Y"))
    offset = spec.get("sectionOffsetMm", 0)
    if not low[index] + 1 < offset < high[index] - 1:
        raise ValueError("Section plane does not cross the component interior")
    if index == 1:
        low[index] = offset
    else:
        high[index] = offset
    clipped = shape.intersect(
        cq.Solid.makeBox(*map(float, high - low), cq.Vector(*low))
    )
    if clipped.wrapped.IsNull() or not clipped.Faces() or not clipped.isValid():
        raise ValueError("Section cut did not produce valid geometry")
    return clipped


def section_hatching(model, spec):
    """Clip hatch lines against native cut faces, including their inner wires.

    Native edge/face Common keeps holes empty. Bounding-box or polygon filling
    would hatch through bores and misrepresent the section's material.
    """
    horizontal, vertical, _normal = basis(spec)
    axis = "XYZ".index(spec.get("sectionAxis", "Y"))
    offset = spec.get("sectionOffsetMm", 0)
    cut_faces = []
    for face in model.Faces():
        surface = BRepAdaptor_Surface(face.wrapped, True)
        if surface.GetType() != GeomAbs_Plane:
            continue
        plane = surface.Plane()
        if (
            abs(vec(plane.Location())[axis] - offset) < 1e-7
            and abs(vec(plane.Axis().Direction())[axis]) > 1 - 1e-8
        ):
            cut_faces.append(face)
    lines = []
    for face in cut_faces:
        vertices = [np.array(v.Center().toTuple()) for v in face.Vertices()]
        # Curved cut faces may have only one vertex: use native face bounds.
        bounds = face.BoundingBox()
        corners = [
            np.array([x, y, z])
            for x in (bounds.xmin, bounds.xmax)
            for y in (bounds.ymin, bounds.ymax)
            for z in (bounds.zmin, bounds.zmax)
        ]
        points = np.array(
            [
                [np.dot(p, horizontal), np.dot(p, vertical)]
                for p in [*vertices, *corners]
            ]
        )
        low, high = points.min(axis=0), points.max(axis=0)
        span = max(float(np.linalg.norm(high - low)), 1)
        spacing = max(1, span / 60)
        origin = np.zeros(3)
        origin[axis] = offset
        for intercept in np.arange(
            low[1] - high[0] - spacing, high[1] - low[0] + spacing, spacing
        ):
            p1 = (
                origin
                + horizontal * (low[0] - span)
                + vertical * (low[0] - span + intercept)
            )
            p2 = (
                origin
                + horizontal * (high[0] + span)
                + vertical * (high[0] + span + intercept)
            )
            common = cq.Edge.makeLine(cq.Vector(*p1), cq.Vector(*p2)).intersect(face)
            for edge in common.Edges():
                if edge.Length() <= 1e-7:
                    continue
                pair = [
                    np.array(p.toTuple()) for p in (edge.startPoint(), edge.endPoint())
                ]
                lines.append(
                    [
                        [float(np.dot(p, horizontal)), float(np.dot(p, vertical))]
                        for p in pair
                    ]
                )
                if len(lines) > 2000:
                    raise ValueError("Section hatching exceeds bounded line count")
    return lines


def without_covered(curves):
    """Visible lines win: hidden lines are left out where a visible line already runs."""
    visible = [np.array(c["points"]) for c in curves if not c["hidden"]]
    if not visible:
        return curves
    a = np.concatenate([p[:-1] for p in visible])
    b = np.concatenate([p[1:] for p in visible])
    along = b - a
    length = np.linalg.norm(along, axis=1)
    keep = length > 1e-9
    a, along, length = a[keep], along[keep], length[keep]
    unit = along / length[:, None]
    result = []
    for curve in curves:
        if not curve["hidden"]:
            result.append(curve)
            continue
        points = np.array(curve["points"])
        if curve["kind"] != "line":
            probes = np.concatenate([points, (points[:-1] + points[1:]) / 2])
            if all(
                np.min(np.linalg.norm(p - a - unit * np.clip(np.sum((p - a) * unit, axis=1), 0, length)[:, None], axis=1))
                < 2 * CURVE_DEFLECTION_MM
                for p in probes
            ):
                continue
            result.append(curve)
            continue
        start, size = points[0], float(np.linalg.norm(points[-1] - points[0]))
        if size < 1e-9:
            continue
        direction = (points[-1] - start) / size
        normal = np.array([-direction[1], direction[0]])
        first, last = (a - start), (a + along - start)
        same = (np.abs(first @ normal) < 1e-5) & (np.abs(last @ normal) < 1e-5)
        spans = sorted((min(s, e), max(s, e)) for s, e in zip(first[same] @ direction, last[same] @ direction))
        at, free = 0.0, []
        for low, high in [*spans, (size, size)]:
            if low - at > 1e-5:
                free.append((at, min(low, size)))
            at = max(at, high)
            if at >= size:
                break
        if free == [(0.0, size)]:
            result.append(curve)
            continue
        for low, high in free:
            result.append({**curve, "points": [(start + direction * n).tolist() for n in (low, high)]})
    return result


def projected_edges(shape, spec):
    horizontal, vertical, normal = basis(spec)
    model = clipped_section(shape, spec) if spec["kind"] == "section" else shape
    algo = HLRBRep_Algo()
    algo.Add(model.wrapped)
    algo.Projector(
        HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*normal), gp_Dir(*horizontal)))
    )
    algo.Update()
    algo.Hide()
    result = HLRBRep_HLRToShape(algo)
    curves = []
    seen = set()
    points_count = 0
    groups = [(False, result.VCompound()), (False, result.OutLineVCompound())]
    if spec.get("hiddenLines", True):
        groups += [(True, result.HCompound()), (True, result.OutLineHCompound())]
    for hidden, wrapped in groups:
        if wrapped.IsNull():
            continue
        for edge in cq.Shape.cast(wrapped).Edges():
            if len(curves) >= MAX_EDGES:
                raise ValueError("Drawing exceeds bounded edge count")
            if edge.Length() < 1e-8:
                continue
            adaptor = BRepAdaptor_Curve(edge.wrapped)
            points = (
                [edge.startPoint(), edge.endPoint()]
                if edge.geomType() == "LINE"
                else edge.sample(CURVE_DEFLECTION_MM)[0]
            )
            points = [[p.x, p.y] for p in points]
            if len(points) < 2:
                continue
            points_count += len(points)
            if points_count > MAX_POINTS:
                raise ValueError(
                    "Drawing curve approximation exceeds bounded point count"
                )
            key = (hidden, tuple(tuple(round(n, 6) for n in p) for p in points))
            reverse = (hidden, tuple(reversed(key[1])))
            if key in seen or reverse in seen:
                continue
            seen.add(key)
            curve = {
                "kind": edge.geomType().lower(),
                "points": points,
                "hidden": hidden,
            }
            if adaptor.GetType() == GeomAbs_Circle:
                circle = adaptor.Circle()
                curve.update(
                    center=[circle.Location().X(), circle.Location().Y()],
                    radius=circle.Radius(),
                    closed=edge.IsClosed(),
                )
            curves.append(curve)
    visible = [p for c in curves if not c["hidden"] for p in c["points"]]
    if not visible:
        raise ValueError("Projection contains no visible geometry")
    # Native projected bounds, separate from approximate display polylines.
    bounds_model = cq.Compound.makeCompound(
        [cq.Shape.cast(s) for hidden, s in groups if not hidden and not s.IsNull()]
    )
    bounds = bounds_model.BoundingBox()
    return {
        "id": spec["id"],
        "kind": spec["kind"],
        "curves": without_covered(curves),
        "bounds": [bounds.xmin, bounds.ymin, bounds.xmax, bounds.ymax],
        "basis": {
            "horizontal": horizontal.tolist(),
            "vertical": vertical.tolist(),
            "normal": normal.tolist(),
        },
        "hatchLines": section_hatching(model, spec)
        if spec["kind"] == "section"
        else [],
        "sectionAxis": spec.get("sectionAxis") if spec["kind"] == "section" else None,
        "sectionOffsetMm": spec.get("sectionOffsetMm")
        if spec["kind"] == "section"
        else None,
    }


def measure_dimension(shape, features, spec):
    kind = spec["kind"]
    if kind == "extent":
        bounds = shape.BoundingBox()
        return {
            "value": getattr(bounds, spec.get("axis", "X").lower() + "len"),
            "unit": "mm",
        }
    first = resolve_reference(features, spec["reference"])
    if kind in {"diameter", "radius"}:
        return {
            "value": first["radiusMm"] * (2 if kind == "diameter" else 1),
            "unit": "mm",
            "feature": first,
        }
    second = resolve_reference(features, spec["secondReference"])
    if kind == "angle":
        if first["kind"] != "plane" or second["kind"] != "plane":
            raise ValueError("Angular dimensions currently require two planar features")
        angle = math.degrees(
            math.acos(
                float(
                    np.clip(
                        abs(
                            np.dot(unit(first["direction"]), unit(second["direction"]))
                        ),
                        0,
                        1,
                    )
                )
            )
        )
        if angle < 1e-7:
            raise ValueError("Angular dimension requires intersecting support planes")
        return {
            "value": angle,
            "unit": "deg",
            "feature": first,
            "secondFeature": second,
            "angleConvention": "acute_support_plane",
        }
    # Distance is along the explicit component axis between resolved support
    # planes/axes. It is not an arbitrary projected silhouette distance.
    axis = "XYZ".index(spec.get("axis", "X"))
    if any(
        f["kind"] == "plane" and abs(unit(f["direction"])[axis]) < 1 - 1e-8
        for f in (first, second)
    ):
        raise ValueError("Distance planes must be normal to the measurement axis")
    if any(
        f["kind"] == "cylinder" and abs(unit(f["direction"])[axis]) > 1e-8
        for f in (first, second)
    ):
        raise ValueError(
            "Distance cylinder axes must be perpendicular to the measurement axis"
        )
    return {
        "value": abs(first["origin"][axis] - second["origin"][axis]),
        "unit": "mm",
        "feature": first,
        "secondFeature": second,
    }


def display_value(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def dimension_text(spec, measured):
    prefix = {"diameter": "Ø", "radius": "R"}.get(spec["kind"], "")
    text = (
        spec.get("before", "")
        + prefix
        + display_value(measured["value"])
        + ("°" if measured["unit"] == "deg" else "")
        + spec.get("after", "")
    )
    if spec.get("basic"):
        return "[" + text + "]"
    upper, lower = spec.get("upperTolerance"), spec.get("lowerTolerance")
    if upper is not None:
        text += (
            " ±" + display_value(upper)
            if upper == lower
            else " +" + display_value(upper) + " / −" + display_value(lower)
        )
    return text


MAX_AUTOMATIC = 60
MAX_STEPS = 8  # sizes in one direction; more would hide the part


def _round_faces(features):
    """Round faces that lie on the same axis with the same radius belong together."""
    groups = {}
    for f in features:
        if f["kind"] != "cylinder":
            continue
        d = unit(f["direction"])
        d = d if d[np.argmax(np.abs(d))] > 0 else -d
        key = (*np.round(d, 6), *np.round(f["origin"], 4), round(f["radiusMm"], 4), f["hole"])
        row = groups.setdefault(key, {"feature": f, "axis": d, "origin": np.array(f["origin"]), "radius": f["radiusMm"],
                                      "hole": f["hole"], "sweep": 0.0, "callout": "", "spans": []})
        row["sweep"] += f["sweep"]
        along = sorted(float(np.dot(np.array(f["direction"]), d) * x) for x in f["span"])
        row["spans"].append(along)
        long = f["span"][1] - f["span"][0]
        if long > row["feature"]["span"][1] - row["feature"]["span"][0]:
            row["feature"] = f
    result = []
    for g in groups.values():
        pieces = []  # stretches of the same diameter with something else between them, such as two bearing seats
        for low, high in sorted(g["spans"]):
            if pieces and low <= pieces[-1][1] + 1e-3:
                pieces[-1][1] = max(pieces[-1][1], high)
            else:
                pieces.append([low, high])
        # A bore with a keyway is still a bore: past half a turn a hole is given by its diameter.
        full = g["sweep"] >= (math.pi + 1e-3 if g["hole"] else 2 * math.pi - 1e-4)
        result.append({**g, "pieces": pieces, "full": full})
    return result


def automatic_specs(views, features, box, callouts=None, extents_only=False):
    """The sizes a workshop needs first, each shown once. Returns (specs, number of sizes left out).

    A size is placed in a view where it is seen true: hole diameters where the hole is a
    circle, shaft diameters and step lengths from the side.
    """
    views = [v for v in views if v["kind"] in BASES]
    specs, left_out, taken = [], 0, set()
    low = np.array([box.xmin, box.ymin, box.zmin])
    high = np.array([box.xmax, box.ymax, box.zmax])

    def add(view, name, **spec):
        nonlocal left_out
        if len(specs) >= MAX_AUTOMATIC:
            left_out += 1
        else:
            specs.append({"id": f"auto_{view['id']}_{name}", "viewId": view["id"], "automatic": True, **spec})

    def end_on(axis):
        return next((v for v in views if abs(np.dot(unit(v["basis"]["normal"]), axis)) > 1 - 1e-8), None)

    def flat(index):
        """A view that shows this direction of the part in its true length."""
        return next((v for v in views if any(abs(v["basis"][k][index]) > 1 - 1e-8 for k in ("horizontal", "vertical"))), None)

    def pointer(f):
        return {k: f[k] for k in ("kind", "origin", "direction")} | {"featureId": f["id"]}

    rounds = [] if extents_only else _round_faces(features)
    for g in rounds:
        g["callout"] = (callouts or {}).get(g["feature"]["id"], "")
        g["along"] = next((k for k in range(3) if g["axis"][k] > 1 - 1e-8), None)
    full = [g for g in rounds if g["full"] and g["along"] is not None]
    outside = [g for g in full if not g["hole"]]
    # A turned part: its largest outside diameter is the whole width of the part.
    main = max(outside, key=lambda g: g["radius"], default=None)
    if main:
        across = [k for k in range(3) if k != main["along"]]
        if any(abs(high[k] - main["origin"][k] - main["radius"]) > 1e-4
               or abs(main["origin"][k] - low[k] - main["radius"]) > 1e-4 for k in across):
            main = None

    for view in views:
        for direction in ("horizontal", "vertical"):
            index = int(np.argmax(np.abs(view["basis"][direction])))
            if index in taken or main and index != main["along"]:
                continue
            taken.add(index)
            add(view, "XYZ"[index], kind="extent", axis="XYZ"[index])
    if extents_only:
        return specs, left_out

    # Diameters. Equal holes share one note with their number.
    steps = {}
    for g in outside:
        steps.setdefault((g["along"], *np.round(g["origin"], 4)), []).append(g)
    alike = {}
    for g in full:
        stepped = not g["hole"] and len(steps[(g["along"], *np.round(g["origin"], 4))]) > 1
        view = None if stepped else end_on(g["axis"])
        g["side"] = view is None
        g["view"] = view or next((v for v in views if any(abs(v["basis"][k][g["along"]]) > 1 - 1e-8 for k in ("horizontal", "vertical"))), None)
        if g["view"] is None:
            g["view"] = end_on(g["axis"])
            g["side"] = False
        if g["view"] is None:
            left_out += 1
            continue
        # Holes share a note only when they are equally deep: a through hole and a blind one are two notes.
        depth = tuple(np.round(g["pieces"], 3).ravel()) if g["hole"] else ()
        alike.setdefault((g["view"]["id"], g["along"], round(g["radius"], 4), g["hole"], g["side"], g["callout"], depth), []).append(g)
    circled = set()
    for rows in alike.values():
        first, count = rows[0], sum(len(g["pieces"]) for g in rows)
        before, _, after = first["callout"].partition("|")
        before = (f"{count}× " if count > 1 else "") + before
        if len(rows) > 2 and main and main["along"] == first["along"]:
            spokes = [g["origin"] - main["origin"] for g in rows]
            reach = [float(np.linalg.norm(p)) for p in spokes]
            u, v = (k for k in range(3) if k != main["along"])
            turns = sorted(math.atan2(p[v], p[u]) for p in spokes)
            gaps = [b - a for a, b in zip(turns, turns[1:])] + [turns[0] + 2 * math.pi - turns[-1]]
            if reach[0] > 1e-3 and max(reach) - min(reach) < 1e-3 and max(gaps) - min(gaps) < 1e-4:
                after += " equally spaced on Ø" + display_value(2 * reach[0])
                circled |= {id(g) for g in rows}
        add(first["view"], first["feature"]["id"], kind="diameter", reference=pointer(first["feature"]), before=before, after=after,
            **({"across": True, "pieces": first["pieces"]} if first["side"] else {}))

    # Where the holes are, measured from the lowest edge of the part, or from the middle of a turned part.
    flats = [f for f in features if f["kind"] == "plane"]
    levels = {}
    for k in range(3):
        for f in flats:
            if abs(unit(f["direction"])[k]) > 1 - 1e-8:
                levels.setdefault(k, {}).setdefault(round(f["origin"][k], 4), f)
    edge = {k: rows[min(rows)] for k, rows in levels.items() if abs(min(rows) - low[k]) < 1e-3}
    done = set()
    # Notches and slot ends are half rounds: they need a position too, unlike rounded corners.
    halves = [g for g in rounds if not g["full"] and g["along"] is not None and g["sweep"] > math.pi - 1e-3]
    for g in halves:
        g["view"] = end_on(g["axis"])
    for g in [*full, *halves]:
        if g is main or id(g) in circled or g["view"] is None:
            continue
        for k in range(3):
            at = round(float(g["origin"][k]), 4)
            if k == g["along"] or (k, at) in done:
                continue
            start = edge.get(k) or (main["feature"] if main and main["along"] == g["along"] else None)
            basis_axes = [int(np.argmax(np.abs(g["view"]["basis"][d]))) for d in ("horizontal", "vertical")]
            view = g["view"] if k in basis_axes else flat(k)
            if start is None or abs(start["origin"][k] - at) < 1e-4 or abs(high[k] - at) < 1e-3:
                continue  # on the edge itself, which the overall size already gives
            done.add((k, at))
            if view is None:
                left_out += 1
                continue
            add(view, f"{g['feature']['id']}_{'XYZ'[k]}", kind="distance", axis="XYZ"[k], reference=pointer(start),
                secondReference=pointer(g["feature"]), place="far")

    # Steps between flat faces: shoulder lengths, thicknesses, slot widths.
    for k, rows in levels.items():
        inner = [at for at in sorted(rows) if abs(at - low[k]) > 1e-3 and abs(at - high[k]) > 1e-3]
        start = edge.get(k)
        if start is None and len(inner) > 1:
            start = rows[inner.pop(0)]
        elif start is None and main and main["along"] != k:
            start = main["feature"]
        view = flat(k)
        if start is None or view is None:
            left_out += len(inner)
            continue
        left_out += max(0, len(inner) - MAX_STEPS)
        for at in inner[:MAX_STEPS]:
            if abs(at - start["origin"][k]) > 1e-3:
                add(view, f"step_{'XYZ'[k]}_{rows[at]['id']}", kind="distance", axis="XYZ"[k], reference=pointer(start),
                    secondReference=pointer(rows[at]), place="near")

    # Rounded corners.
    corners = {}
    for g in rounds:
        if not g["full"]:
            view = end_on(g["axis"])
            if view is None:
                left_out += 1
            else:
                corners.setdefault((view["id"], round(g["radius"], 3)), []).append((view, g))
    for rows in corners.values():
        view, g = rows[0]
        add(view, g["feature"]["id"], kind="radius", reference=pointer(g["feature"]), before=f"{len(rows)}× " if len(rows) > 1 else "")
    return specs, left_out


def other_faces(shape):
    """How many faces the automatic sizes say nothing about: sloped flats, cones and free curves."""
    count = 0
    for face in shape.Faces():
        kind = face.geomType()
        if kind == "PLANE":
            n = np.abs(np.array(face.normalAt().toTuple()))
            count += n.max() < 1 - 1e-8
        else:
            count += kind != "CYLINDER"
    return int(count)


def _same_size(explicit, automatic, features):
    """True when a size the engineer placed already says what the automatic one says."""
    if explicit["kind"] != automatic["kind"]:
        return False
    if automatic["kind"] in ("extent", "distance") and explicit.get("axis", "X") != automatic["axis"]:
        return False
    if automatic["kind"] == "extent":
        return True
    try:
        for key in ("reference", "secondReference"):
            if not automatic.get(key):
                continue
            a, b = resolve_reference(features, explicit[key]), resolve_reference(features, automatic[key])
            gap = np.array(a["origin"]) - np.array(b["origin"])
            if a["kind"] != b["kind"] or np.linalg.norm(gap) > 1e-3 or abs(a.get("radiusMm", 0) - b.get("radiusMm", 0)) > 1e-3:
                return False
        return True
    except (ValueError, KeyError):
        return False


def generate_sheet(shape, definition, spec, identity, bom=None, callouts=None):
    features = feature_inventory(shape)
    views = []
    issues = []
    dimensions = []
    datums = []
    controls = []
    for view in spec["views"]:
        try:
            views.append(projected_edges(shape, view))
        except (ValueError, RuntimeError) as error:
            issues.append({"id": view["id"], "kind": "view", "message": str(error)})
    view_ids = {v["id"] for v in views}
    specs, left_out = [], 0
    if spec.get("autoDimensions", True):
        specs, left_out = automatic_specs(views, features, shape.BoundingBox(), callouts, definition.get("kind") == "assembly")
    # A size placed by the engineer replaces the automatic one, so nothing is said twice.
    explicit = spec.get("dimensions", [])
    specs = [s for s in specs if not any(_same_size(e, s, features) for e in explicit)]
    for annotation in [*specs, *explicit]:
        try:
            if annotation["viewId"] not in view_ids:
                raise ValueError("Drawing view is unresolved")
            measured = measure_dimension(shape, features, annotation)
            if not math.isfinite(measured["value"]):
                raise ValueError("Non-finite dimension")
            dimensions.append(
                {
                    **annotation,
                    **measured,
                    "text": dimension_text(annotation, measured),
                    "status": "resolved",
                }
            )
        except (ValueError, RuntimeError) as error:
            issues.append(
                {"id": annotation["id"], "kind": "dimension", "message": str(error)}
            )
    for datum in spec.get("datums", []):
        try:
            if datum["viewId"] not in view_ids:
                raise ValueError("Datum view is unresolved")
            datums.append(
                {
                    **datum,
                    "feature": resolve_reference(features, datum["reference"]),
                    "status": "resolved",
                }
            )
        except ValueError as error:
            issues.append(
                {"id": datum["label"], "kind": "datum", "message": str(error)}
            )
    resolved_labels = {d["label"] for d in datums}
    for control in spec.get("controls", []):
        try:
            if control["viewId"] not in view_ids:
                raise ValueError("Control view is unresolved")
            if not set(control.get("datums", [])).issubset(resolved_labels):
                raise ValueError("Referenced datum is unresolved")
            feature = resolve_reference(features, control["reference"])
            text = " | ".join(
                [
                    SYMBOLS[control["characteristic"]],
                    ("Ø" if control.get("zone") == "diameter" else "")
                    + display_value(control["toleranceMm"])
                    + (
                        {"MMC": " Ⓜ", "LMC": " Ⓛ"}.get(
                            control.get("materialCondition"), ""
                        )
                    ),
                    *control.get("datums", []),
                ]
            )
            controls.append(
                {
                    **control,
                    "feature": feature,
                    "text": text,
                    "status": "resolved",
                    "conformance": "not_measured",
                    "intent": "engineer_specified",
                }
            )
        except ValueError as error:
            issues.append(
                {"id": control["id"], "kind": "control", "message": str(error)}
            )
    return {
        "schemaVersion": 1,
        "id": spec["id"],
        "componentId": definition["id"],
        "title": spec["title"],
        "partMetadata": definition.get("partMetadata") or {},
        "units": "mm",
        "paper": spec.get("paper", "A3"),
        "projection": spec.get("projection", "third_angle"),
        "standard": spec.get("standard", "ISO"),
        "requestedScale": spec.get("scale"),
        "status": "unresolved" if issues else "draft",
        "identity": identity,
        "views": views,
        "features": features,
        "dimensions": dimensions,
        "datums": datums,
        "controls": controls,
        "issues": issues,
        "sizesLeftOut": left_out,
        "facesLeftOut": other_faces(shape) if spec.get("autoDimensions", True) and definition.get("kind") != "assembly" else 0,
        "notes": spec.get("notes", []),
        "curveDeflectionMm": CURVE_DEFLECTION_MM,
        "bom": bom if spec.get("includeBom") else None,
        "releaseEligible": not issues,
        "manufacturingApproved": False,
        "standardsCoverage": "Supported annotation subset; engineer review required",
    }


def generate_drawings(
    shapes,
    manifest,
    identity,
    bom=None,
    *,
    occurrence_shapes=None,
    validated_occurrences=None,
    callouts=None,
):
    definitions = {d["id"]: d for d in manifest["components"]}
    sheets = [
        generate_sheet(
            shapes[s["componentId"]], definitions[s["componentId"]], s, identity, bom, (callouts or {}).get(s["componentId"])
        )
        for s in manifest.get("drawings", [])
    ]
    instances = {i["id"]: i for i in manifest.get("instances", [])}
    accepted = set(validated_occurrences or [])
    for sheet in sheets:
        sheet["balloons"] = []
        if not sheet.get("bom"):
            continue
        try:
            if sheet["componentId"] != manifest["rootComponentId"]:
                raise ValueError(
                    "This parts list describes the accepted root assembly; use a root assembly sheet."
                )
            if bom.get("identity") != identity or not occurrence_shapes or not accepted:
                raise ValueError(
                    "Drawing BOM requires revision-bound, independently validated occurrences"
                )
            view = next(
                (v for v in sheet["views"] if v["kind"] == "isometric"),
                sheet["views"][0],
            )
            normal = np.array(view["basis"]["normal"])

            def descendants(iid):
                result = []
                for leaf in sorted(accepted):
                    current = leaf
                    while current:
                        if current == iid:
                            result.append(leaf)
                            break
                        current = instances.get(current, {}).get("parentId")
                return result

            for index, row in enumerate(bom["flat"], 1):
                if len(row["occurrenceIds"]) != row["quantity"]:
                    raise ValueError(
                        "Drawing BOM quantity disagrees with its accepted occurrence links"
                    )
                # Point at the copy nearest to the viewer; the others may be hidden behind something.
                found = [
                    (np.array(v.Center().toTuple()), iid, leaf)
                    for iid in row["occurrenceIds"]
                    for leaf in descendants(iid)[:1]
                    for v in occurrence_shapes[leaf].Vertices()
                ]
                if not found:
                    raise ValueError(
                        "Drawing BOM item has no independently validated geometry"
                    )
                point, iid, leaf = max(found, key=lambda x: np.dot(x[0], normal))
                sheet["balloons"].append(
                    {
                        "item": str(index),
                        "viewId": view["id"],
                        "definitionId": row["definitionId"],
                        "bomOccurrenceId": iid,
                        "anchorOccurrenceId": leaf,
                        "occurrenceIds": row["occurrenceIds"],
                        "quantity": row["quantity"],
                        "anchor": point.tolist(),
                        "status": "resolved",
                    }
                )
        except (ValueError, KeyError, IndexError) as error:
            sheet["issues"].append(
                {"id": sheet["id"], "kind": "bom", "message": str(error)}
            )
            sheet["status"] = "unresolved"
            sheet["releaseEligible"] = False
    return {
        "schemaVersion": 1,
        "identity": identity,
        "status": "unresolved" if any(s["issues"] for s in sheets) else "draft",
        "sheets": sheets,
        "manufacturingApproved": False,
    }
