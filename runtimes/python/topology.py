"""Face and edge identity: who made it, how to find it again, and loud failure.

Indexes from the CAD kernel change after every rebuild, so they are never saved
in a design. A picked face is saved by its permanent name (see ``identity.py``)
and a picked edge by the two faces that meet there. A reference written by hand
may instead say which feature made it and what it looks like. Resolution fails
when the expected number is not found; it never takes the nearest one instead.
"""

from __future__ import annotations

import math

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

import identity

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
    """One solid body, the feature that made each face, and the permanent names of each face."""

    def __init__(self, shape, owners=None, names=None, known=()):
        """known: bodies whose unchanged faces are already measured."""
        self.shape = shape
        self.faces = shape.Faces()
        measured = {}
        for body in known:
            for face, info in zip(body.faces, body.infos):
                measured.setdefault(face.hashCode(), []).append((face, info))

        def look(face):
            for other, info in measured.get(face.hashCode(), ()):
                if other.isEqual(face):
                    return info
            return face_info(face)
        self.infos = [look(f) for f in self.faces]
        self.owners = owners or [None] * len(self.faces)
        self.names = names or [[] for _ in self.faces]
        self._edges = self._by_name = self._by_faces = self._corners = None

    @classmethod
    def carried(cls, shape, feature, sources, known=(), born=None):
        """The result of one step.

        sources: [(Body or Named, [(old face, new face)])], the target body first.
        The names always stay. The feature that made a face stays too, unless this step changed its surface.
        """
        body = cls(shape, known=known)
        owners = [None] * len(body.faces)
        for item, pairs in sources:
            for old, new in pairs:
                for name in item.names[old]:
                    if name not in body.names[new]:
                        body.names[new].append(name)
                if owners[new] is None:
                    if isinstance(item, Body):
                        same = item.infos[old]["signature"] == body.infos[new]["signature"] and item.infos[old]["kind"] == body.infos[new]["kind"]
                        owners[new] = item.owners[old] if same else feature
                    else:
                        owners[new] = item.owners[old] if item.owners else feature
        for index, name in (born or {}).items():
            if not body.names[index]:
                body.names[index].append(name)
        body.owners = [owner or feature for owner in owners]
        return body.complete(feature)

    def complete(self, feature):
        """A face the kernel could not explain gets a fingerprint: found while it is the same, lost when it changes."""
        for index, names in enumerate(self.names):
            if not names:
                names.append(f"{self.owners[index] or feature}/{identity.fingerprint(self.infos[index])}")
        return self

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

    def named(self, name):
        if self._by_name is None:
            self._by_name = {}
            for index, names in enumerate(self.names):
                for word in names:
                    self._by_name.setdefault(word, []).append(index)
        return self._by_name.get(name, [])

    def between(self, first, second):
        """Edges where a face with the first name meets a face with the second."""
        if self._by_faces is None:
            self._by_faces = {}
            for index, (_, faces, _) in enumerate(self.edges):
                pairs = {(x, y) if x < y else (y, x) for a in faces for b in faces if a != b for x in self.names[a] for y in self.names[b]}
                for pair in pairs:
                    self._by_faces.setdefault(pair, []).append(index)
        return self._by_faces.get((first, second) if first < second else (second, first), [])

    def beside(self, index):
        """Names of the faces around one face."""
        near = {f for _, faces, _ in self.edges if index in faces for f in faces if f != index}
        return near

    def ends(self, index, first):
        """Faces met at the start and at the end of an edge, walking around the face ``first``."""
        if self._corners is None:
            self._corners = {}
            for number, face in enumerate(self.faces):
                for vertex in face.Vertices():
                    self._corners.setdefault(vertex.hashCode(), []).append((vertex, number))
        edge, own, _ = self.edges[index]
        walked = next((e for e in self.faces[first].Edges() if e.isSame(edge)), edge)

        def around(vertex):
            return {n for v, n in self._corners.get(vertex.hashCode(), ()) if v.isSame(vertex)} - set(own)
        start, end = _walk(walked)
        return around(start), around(end)


def _walk(edge):
    """Start and end corner in the direction in which the face uses this edge."""
    from OCP.TopExp import TopExp
    first, last = TopExp.FirstVertex_s(edge.wrapped, True), TopExp.LastVertex_s(edge.wrapped, True)
    return cq.Shape.cast(first), cq.Shape.cast(last)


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
    return items


def _at(body, target, items, ref, number):
    """Only a face or edge that really lies at this point. The nearest one may be a different one."""
    at = [number(v) for v in ref["at"]]

    def middle(info):
        return min(math.dist(info[k], at) for k in ("mid", "center") if k in info)
    centred = [i for i in items if middle(i[1]) <= 1e-3]
    if centred:
        return centred
    spot = cq.Vertex.makeVertex(*at)
    shapes = body.faces if target == "face" else [e[0] for e in body.edges]
    return [i for i in items if _box_near(shapes[i[0]], at) and shapes[i[0]].distance(spot) <= 1e-3]


def _closest(items, target, at):
    """Help for a new choice. It is told, never taken."""
    def far(info):
        return min((math.dist(info[k], at), info[k]) for k in ("mid", "center") if k in info)
    distance, spot = min(far(info) for _, info, _ in items)
    return f"Nothing lies at that point. The closest {target} that fits the rest is {distance:.4g} mm away, at {[round(v, 4) + 0.0 for v in spot]}."


def _box_near(shape, at):
    b = shape.BoundingBox()
    return b.xmin - 0.01 <= at[0] <= b.xmax + 0.01 and b.ymin - 0.01 <= at[1] <= b.ymax + 0.01 and b.zmin - 0.01 <= at[2] <= b.zmax + 0.01


def _named(body, ref, target):
    """Indexes chosen by permanent names. All pieces, unless the reference says which piece."""
    if target == "face":
        found = body.named(ref["id"])
        if ref.get("beside") is not None:
            wanted = set(ref["beside"])
            found = [i for i in found if wanted <= {n for f in body.beside(i) for n in body.names[f]}]
        return found
    first, second = ref["meets"]
    found = body.between(first, second)
    if ref.get("ends") is not None:
        wanted = [set(side) for side in ref["ends"]]

        def same(index):
            for face in body.edges[index][1]:
                if first in body.names[face]:
                    have = [{n for f in side for n in body.names[f]} for side in body.ends(index, face)]
                    if all(w <= h for w, h in zip(wanted, have)):
                        return True
            return False
        found = [i for i in found if same(i)]
    return found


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
    if not isinstance(ref, dict) or not any(ref.get(k) is not None for k in ("id", "meets",
            "feature", "between", "kind", "normal", "parallel", "radius", "diameter", "extreme", "at", "hole", "all")):
        raise ReferenceError_(f"Say which {target} to use, for example by feature, direction or position.")
    if ref.get("id") is not None or ref.get("meets") is not None:
        return _by_identity(body, ref, target, number)
    found = _filter(_items(body, target), ref, number)
    hint = ""
    if ref.get("at") is not None and found:
        rest, found = found, _at(body, target, found, ref, number)
        if not found:
            hint = " " + _closest(rest, target, [number(v) for v in ref["at"]])
    expect = ref.get("expect", 1 if ref.get("at") is not None else None)
    if not found or expect is not None and len(found) != int(expect):
        wanted = f"{int(expect)}" if expect is not None else "at least 1"
        raise ReferenceError_(f"This {target} selection found {len(found)}, but needs {wanted} ({_words(ref)}). "
                              f"The shape changed, so please choose again.{hint}")
    return [i for i, _, _ in found]


def _by_identity(body, ref, target, number):
    meets = ref.get("meets")
    if (target == "face") != (meets is None):
        raise ReferenceError_(f"This selection is for {'an edge' if meets else 'a face'}, but a {target} is needed.")
    if meets is not None and (not isinstance(meets, (list, tuple)) or len(meets) != 2):
        raise ReferenceError_("An edge is chosen by the two faces that meet there.")
    found = _named(body, ref, target)
    if ref.get("at") is not None and found:
        keep = {i for i, _, _ in _at(body, target, [i for i in _items(body, target) if i[0] in set(found)], ref, number)}
        found = [i for i in found if i in keep]
    expect = ref.get("expect")
    if not found or expect is not None and len(found) != int(expect):
        what = ref["id"] if meets is None else " and ".join(meets)
        state = f"This {target} is gone" if not found else f"This {target} is now in {len(found)} pieces"
        raise ReferenceError_(f"{state} ({what}). Something before it changed the shape, so please choose again.")
    return list(found)


def describe(body, target, index, groups=None):
    """The permanent reference of a clicked face or edge.

    The name alone means every piece of it, so a later cut through it changes
    nothing. When it is already in pieces, the faces around this piece say which
    one it is. The exact position is the last resort: it is found again only
    while it stays there.
    """
    info = body.infos[index] if target == "face" else body.edges[index][2]
    here = [round(v, 4) for v in info.get("mid", info["center"])]
    if target == "face":
        label = {"feature": body.owners[index]}
        for name in body.names[index]:
            if body.named(name) == [index]:
                return {"id": name, **label}
        name = body.names[index][0]
        around = sorted({body.names[f][0] for f in body.beside(index)})
        ref = {"id": name, "beside": around, "expect": 1, **label}
        return ref if around and _named(body, ref, target) == [index] else {"id": name, "at": here, "expect": 1, **label}
    faces = body.edges[index][1]
    label = {"between": sorted({body.owners[f] for f in faces})}
    pairs = [(a, b) for a in faces for b in faces if a < b]
    for a, b in pairs:
        for first in body.names[a]:
            for second in body.names[b]:
                if body.between(first, second) == [index]:
                    return {"meets": [first, second], **label}
    a, b = pairs[0]
    meets = [body.names[a][0], body.names[b][0]]
    ends = [sorted({body.names[f][0] for f in side}) for side in body.ends(index, a)]
    ref = {"meets": meets, "ends": ends, "expect": 1, **label}
    return ref if _named(body, ref, target) == [index] else {"meets": meets, "at": here, "expect": 1, **label}
