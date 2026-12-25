"""Permanent names for faces, carried by the kernel's own history.

A face gets its name once, when a feature makes it: the feature, and the sketch
line, hole number or side it came from. Every later step asks the kernel what
became of each face. Position and looks never decide a name, because two
different faces can share them.

A face that the kernel cannot explain gets a fingerprint of its exact geometry.
It is found again only while nothing about it changed.
"""

from __future__ import annotations

import hashlib
import math

import cadquery as cq
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopTools import TopTools_ListOfShape

LONGEST = 72


def short(name):
    """Names of copies of copies grow; past a limit the end becomes a digest."""
    if len(name) <= LONGEST:
        return name
    head = name.split("/", 1)[0][:48]
    return f"{head}/#{hashlib.sha256(name.encode()).hexdigest()[:16]}"


def fingerprint(info):
    """Exact kind, place and size of a face or edge, for the ones without a history."""
    facts = [info["kind"], *(round(v, 4) + 0.0 for v in (*info["center"], info.get("area", 0), info.get("radius") or 0, *info["box"]))]
    return "~" + hashlib.sha256(repr(facts).encode()).hexdigest()[:12]


class Named:
    """A shape whose faces carry names. ``names[i]`` lists every name of face i, the oldest first."""

    def __init__(self, shape, names=None, owners=None):
        self.shape = shape
        count = len(shape.Faces())
        self.names = names or [[] for _ in range(count)]
        self.owners = owners  # only bodies used as tools know who made each face
        if len(self.names) != count or owners is not None and len(owners) != count:
            raise ValueError("Every face needs its own list of names.")

    def renamed(self, shape, ending):
        """The same faces on a moved or mirrored copy. The kernel keeps their order."""
        return Named(shape, [[short(n + ending) for n in names] for names in self.names])


def bundle(parts):
    """Several tools used in one step."""
    if len(parts) == 1:
        return parts[0]
    owners = [o for p in parts for o in p.owners] if all(p.owners is not None for p in parts) else None
    return Named(cq.Compound.makeCompound([p.shape for p in parts]), [n for p in parts for n in p.names], owners)


class Places:
    """Finds a kernel shape among the faces of a result."""

    def __init__(self, faces):
        self.table = {}
        for index, face in enumerate(faces):
            self.table.setdefault(face.hashCode(), []).append((face, index))

    def find(self, shape):
        for face, index in self.table.get(shape.hashCode(), ()):
            if face.isSame(shape):
                return index
        return None


def follow(history, faces, places):
    """[(index of the old face, index of the new face)] according to the kernel."""
    found = []
    for old, face in enumerate(faces):
        same = places.find(face)
        if same is not None:  # still there as it was; asking the kernel is slow
            found.append((old, same))
            continue
        if history.IsDeleted(face.wrapped) if hasattr(history, "IsDeleted") else history.IsRemoved(face.wrapped):
            continue
        changed = [cq.Shape.cast(s) for s in history.Modified(face.wrapped)]
        for piece in changed or [face]:
            new = places.find(piece)
            if new is not None and (old, new) not in found[-4:]:
                found.append((old, new))
    return found


def made_from(history, shape, places):
    """New faces that the kernel made from this face, edge or corner."""
    return [i for i in (places.find(cq.Shape.cast(s)) for s in history.Generated(shape.wrapped)) if i is not None]


BOOLEANS = {"join": BRepAlgoAPI_Fuse, "cut": BRepAlgoAPI_Cut, "intersect": BRepAlgoAPI_Common}


def _list(shape):
    out = TopTools_ListOfShape()
    out.Append(shape.wrapped)
    return out


def boolean(operation, base, tool):
    """The same boolean CadQuery makes, but the history is kept."""
    maker = BOOLEANS[operation]()
    maker.SetArguments(_list(base))
    maker.SetTools(_list(tool))
    maker.SetRunParallel(True)
    maker.Build()
    return cq.Shape.cast(maker.Shape()), maker


def merged(shape):
    """Join faces and edges that were split without need, keeping the history."""
    maker = ShapeUpgrade_UnifySameDomain(shape.wrapped, True, True, True)
    maker.AllowInternalEdges(False)
    maker.Build()
    return cq.Shape.cast(maker.Shape()), maker.History()


def matched(old_faces, new_faces, new_infos):
    """Repairs rebuild faces without a history but leave them where they are: [(old, new)].

    A pair counts only when exactly one old face holds every test point of the new one.
    """
    places, pairs = Places(old_faces), []
    boxes = [f.BoundingBox() for f in old_faces]
    for new, (face, info) in enumerate(zip(new_faces, new_infos)):
        old = places.find(face)
        if old is None:
            box, holds = info["box"], []
            points = inside(face)
            for index, (other, b) in enumerate(zip(old_faces, boxes)):
                slack = 1e-3
                if box[0] < b.xmin - slack or box[1] < b.ymin - slack or box[2] < b.zmin - slack \
                        or box[3] > b.xmax + slack or box[4] > b.ymax + slack or box[5] > b.zmax + slack \
                        or other.geomType().lower() != info["kind"]:
                    continue
                if points and all(other.distance(p) < 1e-5 for p in points):
                    holds.append(index)
            old = holds[0] if len(holds) == 1 else None
        if old is not None:
            pairs.append((old, new))
    return pairs


def inside(face):
    """A few points that surely lie on the face."""
    try:
        u0, u1, v0, v1 = face._uvBounds()
        spots = [face.positionAt(u0 + (u1 - u0) * s, v0 + (v1 - v0) * t) for s in (.23, .5, .81) for t in (.31, .5, .74)]
    except Exception:
        return []
    points = [cq.Vertex.makeVertex(*p.toTuple()) for p in spots]
    return [p for p in points if face.distance(p) < 1e-7][:4]


def by_rule(shape, fid, rule):
    """Name the faces of a simple solid. ``rule(face)`` gives a word; a word used twice is not a name."""
    words = [rule(face) for face in shape.Faces()]
    return Named(shape, [[short(f"{fid}/{w}")] if w and words.count(w) == 1 else [] for w in words])


def box_rule(face):
    n = face.normalAt().toTuple()
    axis = max(range(3), key=lambda i: abs(n[i]))
    return "xyz"[axis] + ("+" if n[axis] > 0 else "-")


def round_rule(start, axis, height, inner=0):
    """Side, start, end and bore of a cylinder, cone or tube."""
    def rule(face):
        kind = face.geomType()
        if kind == "PLANE":
            along = sum((c - s) * a for c, s, a in zip(face.Center().toTuple(), start, axis))
            return "end" if along > height / 2 else "start"
        if kind in ("CYLINDER", "CONE"):
            if inner:
                u0, u1, v0, v1 = face._uvBounds()
                p = face.positionAt((u0 + u1) / 2, (v0 + v1) / 2)
                n = face.normalAt(p).toTuple()
                off = [a - b for a, b in zip(p.toTuple(), start)]
                t = sum(o * a for o, a in zip(off, axis))
                return "side" if sum((o - t * a) * m for o, a, m in zip(off, axis, n)) > 0 else "bore"
            return "side"
        return None
    return rule


class Lines:
    """The named lines of a sketch, found again on the edges of a solid made from it."""

    def __init__(self, marks):
        """marks: [(name, middle point, length)] in world coordinates."""
        self.marks = [(name, tuple(point), length) for name, point, length in marks]
        self.cells = {}
        for row in self.marks:
            self.cells.setdefault(self._cell(row[1]), []).append(row)

    @staticmethod
    def _cell(point):
        return tuple(math.floor(v / 0.5) for v in point)

    def find(self, edge):
        try:
            middle, length = edge.positionAt(0.5).toTuple(), edge.Length()
        except Exception:
            return None
        cell, best = self._cell(middle), None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for name, point, size in self.cells.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()):
                        away = math.dist(point, middle)
                        if away < 1e-5 and abs(size - length) < 1e-5 * max(1, length) and (best is None or away < best[0]):
                            best = (away, name)
        return best and best[1]


def from_sketch(shape, fid, lines, regions, plane):
    """Name a solid grown from a sketch: one side face for each sketch line, and its two ends.

    plane: (point, normal) of the sketch as placed for this feature.
    regions: which outside shape each sketch shape belongs to, so a new hole does not rename the end face.
    """
    faces = shape.Faces()
    point, normal = plane

    def on_plane(face):
        if face.geomType() != "PLANE":
            return False
        n, c = face.normalAt().toTuple(), face.Center().toTuple()
        return abs(sum(a * b for a, b in zip(n, normal))) > 1 - 1e-9 \
            and abs(sum((a - b) * d for a, b, d in zip(c, point, normal))) < 1e-5
    flat = [on_plane(face) for face in faces]
    table, words = {}, [set() for _ in faces]
    for index, face in enumerate(faces):
        for edge in face.Edges():
            table.setdefault(edge.hashCode(), [edge, set()])[1].add(index)
    named = {}
    for edge, near in table.values():
        name = lines.find(edge)
        if name:
            for index in near:
                if not flat[index]:
                    words[index].add(name)
                    named[name] = index
    # A full turn closes on itself, so some sketch lines leave no edge behind. Their middle still lies on the face.
    left = [(n, p) for n, p, _ in lines.marks if n not in named]
    if left and not any(flat) and len(left) * len(faces) <= 40000:
        for name, middle in left:
            spot = cq.Vertex.makeVertex(*middle)
            on = [i for i, face in enumerate(faces) if face.distance(spot) < 1e-6]
            if len(on) == 1:
                words[on[0]].add(name)
    # An end face takes the name of the outside shape it closes.
    neighbours = [set() for _ in faces]
    for _, near in table.values():
        for index in near:
            neighbours[index] |= near - {index}
    names = []
    for index, face in enumerate(faces):
        word = None
        if len(words[index]) == 1:
            word = f"side.{next(iter(words[index]))}"
        elif not words[index] and face.geomType() == "PLANE":
            outer = {regions.get(w.split(".")[0], w.split(".")[0]) for n in neighbours[index] for w in words[n]}
            if len(outer) == 1:
                word = ("start." if flat[index] else "end.") + next(iter(outer))
        names.append(word)
    return Named(shape, [[short(f"{fid}/{w}")] if w and names.count(w) == 1 else [] for w in names])


def along(tool, fid, parts):
    """Name the later pieces of a sweep or a loft with several sections.

    ``parts`` names each piece of the path. Behind a corner, each side face goes on in exactly one new face.
    """
    faces, table = tool.shape.Faces(), {}
    for index, face in enumerate(faces):
        for edge in face.Edges():
            table.setdefault(edge.hashCode(), set()).add(index)
    near = [set().union(*(table[e.hashCode()] for e in face.Edges())) - {i} for i, face in enumerate(faces)]
    start = f"{fid}/side."
    level = {i: names[0] for i, names in enumerate(tool.names) if names and names[0].startswith(start)}
    done, layers = set(level), [level]
    ends = {i for i, names in enumerate(tool.names) if names and i not in level}
    while level:
        following = {}
        for index in range(len(faces)):
            if index in done or index in ends and len(layers) >= len(parts):
                continue
            touching = [i for i in near[index] if i in level]
            if len(touching) == 1:
                following[index] = level[touching[0]]
        if not following:
            break
        layers.append(following)
        done |= set(following)
        level = following
    if len(layers) != len(parts) or None in parts or len(set(parts)) != len(parts):
        # The pieces do not match the path, so only the first ones are sure.
        return tool if len(layers) == 1 else Named(tool.shape, [n if i in layers[0] else [] for i, n in enumerate(tool.names)])
    names = [list(n) for n in tool.names]
    for part, layer in zip(parts, layers):
        for index, name in layer.items():
            names[index] = [short(f"{name}~{part}")]
    if len(layers) > 1:
        flat = [i for i, n in enumerate(names) if not n and faces[i].geomType() == "PLANE"]
        if len(flat) == 1:
            names[flat[0]] = [f"{fid}/end"]
    words = [n[0] if n else None for n in names]
    return Named(tool.shape, [n if n and words.count(n[0]) == 1 else [] for n in names])


def marks_of(edges):
    """[(name, middle point, length)] of [(name, edge)]."""
    return [(name, edge.positionAt(0.5).toTuple(), edge.Length()) for name, edge in edges]


def tolerance(shape):
    return max((BRep_Tool.Tolerance_s(f.wrapped) for f in shape.Faces()), default=0.0)
