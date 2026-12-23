"""Face and edge identity: who made it, how to find it again, and loud failure.

Indexes from the CAD kernel change after every rebuild, so they are never saved
in a design. A saved reference says which feature made the face or edge and
what it looks like. Resolution fails when the expected number is not found.
"""

from __future__ import annotations

import math

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


class ReferenceError_(ValueError):
    """A saved reference no longer points at exactly what the engineer chose."""


def direction(value):
    if isinstance(value, str):
        text = value.strip().upper()
        sign = -1 if text.startswith("-") else 1
        axis = AXES.get(text.lstrip("+-"))
        if axis is None:
            raise ReferenceError_(f"'{value}' is not a direction. Use +X, -X, +Y, -Y, +Z or -Z.")
        return tuple(sign * v for v in axis)
    size = math.sqrt(sum(float(v) ** 2 for v in value))
    if size < 1e-12:
        raise ReferenceError_("A direction cannot be zero.")
    return tuple(float(v) / size for v in value)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _xyz(p):
    return (p.X(), p.Y(), p.Z())


def _canon(v):
    """Same line, either way round, gives the same tuple."""
    lead = next((c for c in v if abs(c) > 1e-7), 1)
    return tuple(-c for c in v) if lead < 0 else tuple(v)


def _near_axis(origin, axis):
    t = dot(origin, axis)
    return tuple(o - t * a for o, a in zip(origin, axis))


def _key(*values):
    return tuple(round(v, 4) + 0.0 for v in values)


def face_info(face):
    kind = face.geomType().lower()
    box = face.BoundingBox()
    info = {"kind": kind, "area": face.Area(), "center": face.Center().toTuple(),
            "box": [box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax]}
    surface = BRepAdaptor_Surface(face.wrapped, True)
    if kind == "plane":
        info["normal"] = face.normalAt().toTuple()
        axis = _canon(info["normal"])
        info["signature"] = ("plane", *_key(*axis, dot(info["center"], axis)))
    elif kind in ("cylinder", "cone"):
        shape = surface.Cylinder() if kind == "cylinder" else surface.Cone()
        axis = _canon(_xyz(shape.Axis().Direction()))
        info["axis"] = axis
        info["origin"] = _near_axis(_xyz(shape.Location()), axis)
        info["radius"] = shape.Radius() if kind == "cylinder" else shape.RefRadius()
        extra = (info["radius"],) if kind == "cylinder" else (*_xyz(shape.Apex()), abs(shape.SemiAngle()))
        info["signature"] = (kind, *_key(*axis, *info["origin"], *extra))
    elif kind == "sphere":
        shape = surface.Sphere()
        info["radius"] = shape.Radius()
        info["origin"] = _xyz(shape.Location())
        info["signature"] = ("sphere", *_key(*info["origin"], info["radius"]))
    elif kind == "torus":
        shape = surface.Torus()
        info["radius"] = shape.MinorRadius()
        info["origin"] = _xyz(shape.Location())
        axis = _canon(_xyz(shape.Axis().Direction()))
        info["axis"] = axis
        info["signature"] = ("torus", *_key(*axis, *info["origin"], shape.MajorRadius(), shape.MinorRadius()))
    else:
        info["signature"] = None
    return info


def hollow(face, info):
    """True for a hole wall: the outward normal of the solid points at the axis."""
    if info["kind"] not in ("cylinder", "cone"):
        return False
    point = face.Center()
    try:
        u0, u1, v0, v1 = face._uvBounds()
        point = face.positionAt((u0 + u1) / 2, (v0 + v1) / 2)
        normal = face.normalAt(point).toTuple()
    except Exception:
        normal = face.normalAt().toTuple()
    p = point.toTuple()
    t = dot([a - b for a, b in zip(p, info["origin"])], info["axis"])
    outward = [a - o - t * d for a, o, d in zip(p, info["origin"], info["axis"])]
    return dot(outward, normal) < 0


class Body:
    """One solid body plus the history needed to find its faces again."""

    def __init__(self, shape, owners=None):
        self.shape = shape
        self.faces = shape.Faces()
        self.infos = [face_info(f) for f in self.faces]
        self.owners = owners or [None] * len(self.faces)
        self._edges = None

    @classmethod
    def after(cls, shape, previous, feature):
        """Carry each surviving surface's owner; anything new belongs to ``feature``."""
        body = cls(shape)
        known, freeform = {}, []
        for item in previous or ():
            for face, info, owner in zip(item.faces, item.infos, item.owners):
                known.setdefault(face.hashCode(), owner)
                if info["signature"]:
                    known.setdefault(info["signature"], owner)
                else:
                    freeform.append((face, info, owner))
        for index, (face, info) in enumerate(zip(body.faces, body.infos)):
            owner = known.get(face.hashCode()) or (known.get(info["signature"]) if info["signature"] else None)
            if owner is None and not info["signature"]:
                for other, facts, name in freeform:
                    if facts["kind"] == info["kind"] and _covers(other, facts, face):
                        owner = name
                        break
            body.owners[index] = owner or feature
        return body

    @property
    def edges(self):
        if self._edges is None:
            table = {}
            for index, face in enumerate(self.faces):
                for edge in face.Edges():
                    table.setdefault(edge.hashCode(), [edge, []])[1].append(index)
            self._edges = []
            closed = bool(self.shape.Solids())
            for edge, faces in table.values():
                if closed and len(set(faces)) < 2:
                    continue  # seam line of a cylinder or ball, not a real edge
                self._edges.append((edge, sorted(set(faces)), edge_info(edge)))
        return self._edges


def _covers(old, old_info, new):
    """A trimmed free-form face still lies on the face it came from."""
    a, b = old_info["box"], new.BoundingBox()
    if b.xmin < a[0] - 1e-3 or b.ymin < a[1] - 1e-3 or b.zmin < a[2] - 1e-3 \
            or b.xmax > a[3] + 1e-3 or b.ymax > a[4] + 1e-3 or b.zmax > a[5] + 1e-3:
        return False
    try:
        u0, u1, v0, v1 = new._uvBounds()
        points = [new.positionAt(u0 + (u1 - u0) * s, v0 + (v1 - v0) * t) for s, t in ((0.4, 0.4), (0.6, 0.55))]
        return all(old.distance(cq.Vertex.makeVertex(*p.toTuple())) < 1e-4 for p in points)
    except Exception:
        return False


def edge_info(edge):
    kind = edge.geomType().lower()
    curve = BRepAdaptor_Curve(edge.wrapped)
    info = {"kind": kind, "length": edge.Length(), "center": edge.positionAt(0.5).toTuple()}
    if kind == "line":
        info["direction"] = _canon(_xyz(curve.Line().Direction()))
    elif kind == "circle":
        circle = curve.Circle()
        info.update(radius=circle.Radius(), axis=_canon(_xyz(circle.Axis().Direction())),
                    center=_xyz(circle.Location()), closed=edge.IsClosed())
        if not info["closed"]:  # arcs of one circle share a centre; a point on the arc tells them apart
            info["mid"] = edge.positionAt(0.5).toTuple()
    return info


def _filter(items, ref, number):
    """items: (index, info, owners:set). Returns surviving items."""
    if ref.get("feature"):
        items = [i for i in items if ref["feature"] in i[2]]
    if ref.get("between"):
        wanted = set(ref["between"])
        items = [i for i in items if wanted <= i[2]]
    if ref.get("kind"):
        items = [i for i in items if i[1]["kind"] == ref["kind"]]
    if ref.get("hole") is not None:
        items = [i for i in items if i[1].get("hole", False) == bool(ref["hole"])]
    if ref.get("normal") is not None:
        n = direction([number(v) for v in ref["normal"]] if not isinstance(ref["normal"], str) else ref["normal"])
        items = [i for i in items if i[1].get("normal") and dot(i[1]["normal"], n) > 0.9999]
    if ref.get("parallel") is not None:
        n = direction([number(v) for v in ref["parallel"]] if not isinstance(ref["parallel"], str) else ref["parallel"])
        # Straight edges have a direction; round faces have an axis. A round edge is neither.
        name = "direction" if items and "length" in items[0][1] else "axis"
        items = [i for i in items if i[1].get(name) and abs(dot(i[1][name], n)) > 0.9999]
    for name, factor in (("radius", 1), ("diameter", 0.5)):
        if ref.get(name) is not None:
            r = number(ref[name]) * factor
            items = [i for i in items if i[1].get("radius") is not None and abs(i[1]["radius"] - r) <= 1e-3 + 1e-4 * r]
    if ref.get("extreme") and items:
        n = direction(ref["extreme"])
        best = max(dot(i[1]["center"], n) for i in items)
        items = [i for i in items if dot(i[1]["center"], n) >= best - 1e-4 * max(1, abs(best))]
    if ref.get("at") is not None and items:
        at = [number(v) for v in ref["at"]]
        items = [min(items, key=lambda i: min(math.dist(i[1][k], at) for k in ("mid", "center") if k in i[1]))]
    return items


def _items(body, target):
    """(index, facts, owners) of every face or edge."""
    if target == "face":
        for face, info in zip(body.faces, body.infos):
            if "hole" not in info:
                info["hole"] = hollow(face, info)
        return [(i, info, {body.owners[i]}) for i, info in enumerate(body.infos)]
    return [(i, info, {body.owners[f] for f in faces}) for i, (_, faces, info) in enumerate(body.edges)]


def _words(ref):
    return ", ".join(f"{k} {v}" for k, v in ref.items() if k not in ("expect", "label") and v is not None)


def select(body, ref, target, number=float):
    """Resolve one saved reference to kernel faces or edges."""
    if not isinstance(ref, dict) or not any(ref.get(k) is not None for k in
            ("feature", "between", "kind", "normal", "parallel", "radius", "diameter", "extreme", "at", "hole", "all")):
        raise ReferenceError_(f"Say which {target} to use, for example by feature, direction or position.")
    found = _filter(_items(body, target), ref, number)
    expect = ref.get("expect", 1 if ref.get("at") is not None else None)
    if not found or expect is not None and len(found) != int(expect):
        wanted = f"{int(expect)}" if expect is not None else "at least 1"
        raise ReferenceError_(f"This {target} selection found {len(found)}, but needs {wanted} ({_words(ref)}). "
                              "The shape changed, so please choose again.")
    return [i for i, _, _ in found]


def describe(body, target, index, groups=None):
    """Turn a clicked face or edge into the most durable reference that is unique.

    Pass the same ``groups`` dictionary for every face and edge of one body, so
    the search by feature is done once.
    """
    groups = {} if groups is None else groups
    if target == "face":
        info, owners = body.infos[index], [body.owners[index]]
        info["hole"] = hollow(body.faces[index], info)
    else:
        _, faces, info = body.edges[index]
        owners = sorted({body.owners[f] for f in faces})
    base = {"feature": owners[0]} if len(owners) == 1 else {"between": owners}
    base["kind"] = info["kind"]
    extras = [{}]
    if info.get("normal"):
        extras.append({"normal": [round(v, 6) for v in info["normal"]]})
    if info.get("direction"):
        extras.append({"parallel": [round(v, 6) for v in info["direction"]]})
    if info.get("radius"):
        extras.append({"radius": round(info["radius"], 5)})
    if info.get("hole"):
        extras.append({"hole": True})
    tried = []
    for n, a in enumerate(extras):
        tried += [{**base, **a, **b} for b in extras[n:] if {**base, **a, **b} not in tried]
    tried += [{**t, "extreme": e} for t in tried[:] for e in ("+Z", "-Z", "+X", "-X", "+Y", "-Y")]
    key = (target, *owners, info["kind"])
    if key not in groups:
        if target not in groups:
            groups[target] = _items(body, target)
        groups[key] = _filter(groups[target], base, float)
    for ref in tried:
        found = _filter(groups[key], {k: v for k, v in ref.items() if k not in base}, float)
        if len(found) == 1 and found[0][0] == index:
            return {**ref, "expect": 1}
    richest = max(tried, key=len) if tried else base
    richest = {k: v for k, v in richest.items() if k != "extreme"}
    return {**richest, "at": [round(v, 4) for v in info.get("mid", info["center"])], "expect": 1}
