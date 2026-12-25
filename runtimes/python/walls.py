"""Does every wall have a thickness, and do the faces meet where they should?

The kernel can call a solid valid although two holes touch along a line, or a floor is a
hundredth of a micrometre thick. Nobody can make or calculate such a part.

Measuring the distance between two curved faces takes the kernel about 0.03 seconds, and a part has
thousands of pairs. So most pairs are first shown to be far enough apart: points on one face, the exact
distance of each point to the simple surface of the other, minus the size of the patch the point stands for.
"""
import time

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
from OCP.gp import gp_Pnt2d
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_OUT, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape
import numpy as np

THIN = 0.05  # mm: closer than this is worth a question
ROUNDS, MOST_PATCHES, OUTLINE = 5, 3000, 2000


def looseness(shape):
    """The largest distance, in mm, by which faces and edges of this shape miss each other. A clean shape has about 0.0000001."""
    return ShapeAnalysis_ShapeTolerance().Tolerance(shape.wrapped, 1)


def bare_line(shape):
    """The middle of a line where more than two faces meet: the wall there has no thickness."""
    table = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, table)
    for i in range(1, table.Extent() + 1):
        if table.FindFromIndex(i).Size() > 2:
            return cq.Shape.cast(table.FindKey(i)).positionAt(0.5).toTuple()
    return None


def _array(v):
    return np.array([v.X(), v.Y(), v.Z()])


class Simple:
    """A plane, cylinder, cone, ball or ring: points on the face, and the distance of points to its endless surface."""

    outline = None
    KINDS = ("plane", "cylinder", "cone", "sphere", "torus")

    def __init__(self, face, info):
        self.kind, self.box, surface = info["kind"], np.array(info["box"]), BRepAdaptor_Surface(face.wrapped, True)
        shape = getattr(surface, self.kind.capitalize())()
        frame = shape.Position()
        self.o, self.x, self.y, self.z = (_array(v) for v in (frame.Location(), frame.XDirection(), frame.YDirection(), frame.Direction()))
        self.r = 0.0 if self.kind == "plane" else shape.RefRadius() if self.kind == "cone" else \
            shape.MajorRadius() if self.kind == "torus" else shape.Radius()
        self.small, self.slope = shape.MinorRadius() if self.kind == "torus" else 0.0, shape.SemiAngle() if self.kind == "cone" else 0.0
        self.face, self.range = face, face._uvBounds()

    def points(self, u, v):
        """Points, and how far 1 of u and 1 of v can move them."""
        one, c, s = np.ones_like(u), np.cos(u), np.sin(u)
        if self.kind == "plane":
            return self.o + np.outer(u, self.x) + np.outer(v, self.y), one, one
        if self.kind in ("cylinder", "cone"):
            out, up, steep = self.r + v * np.sin(self.slope), v * np.cos(self.slope), one
        elif self.kind == "sphere":
            out, up, steep = self.r * np.cos(v), self.r * np.sin(v), self.r * one
        else:
            out, up, steep = self.r + self.small * np.cos(v), self.small * np.sin(v), self.small * one
        return self.o + np.outer(out * c, self.x) + np.outer(out * s, self.y) + np.outer(up, self.z), np.abs(out), steep

    def away(self, points):
        """Never more than the true distance to the face."""
        d = points - self.o
        z = d @ self.z
        if self.kind == "plane":
            near = np.abs(z)
        elif self.kind == "sphere":
            near = np.abs(np.linalg.norm(d, axis=1) - self.r)
        else:
            r = np.sqrt(np.maximum(0, (d * d).sum(axis=1) - z * z))
            if self.kind == "torus":
                near = np.abs(np.hypot(r - self.r, z) - self.small)
            else:
                c, line = np.cos(self.slope), self.r + z * np.tan(self.slope)
                near = np.minimum(np.abs(r - line), np.abs(r + line)) * c
        return np.maximum(near, outside(points, self.box))


    def clear_of(self, box, limit):
        """True when a box surely stays away from a flat face: it passes beside the face or through a hole in it."""
        if self.kind != "plane":
            return False
        if self.outline is None:
            edges = self.face.Edges()
            step = max(sum(e.Length() for e in edges) / OUTLINE, 1e-6)
            points = [e.positions([i / n for i in range(n + 1)]) for e in edges for n in [max(1, int(np.ceil(e.Length() / step)))]]
            flat = np.array([p.toTuple() for row in points for p in row]) - self.o
            self.outline = np.column_stack([flat @ self.x, flat @ self.y]), step, BRepTopAdaptor_FClass2d(self.face.wrapped, 1e-7)
        border, step, inside = self.outline
        corners = np.array([[box[i + 3 * (k >> i & 1)] for i in range(3)] for k in range(8)]) - self.o
        flat = np.column_stack([corners @ self.x, corners @ self.y])
        low, high = flat.min(axis=0), flat.max(axis=0)
        middle, reach = (low + high) / 2, np.linalg.norm(high - low) / 2
        # No point of the outline is farther than one step from a measured point, also when an edge is not measured evenly.
        if np.sqrt(((border - middle) ** 2).sum(axis=1).min()) - step - reach <= limit:
            return False
        return inside.Perform(gp_Pnt2d(*middle)) == TopAbs_OUT


def outside(points, box):
    gap = np.maximum(0, np.maximum(box[:3] - points, points - box[3:]))
    return np.sqrt((gap * gap).sum(axis=1))


def surely_apart(one, away, limit):
    """True when no point of `one` can be within the limit. False means: measure it."""
    u0, u1, v0, v1 = one.range
    reach = np.array([[u0, v0, u1 - u0, v1 - v0]])
    for _ in range(ROUNDS):
        parts = reach[:, 2:] / 4
        reach = np.concatenate([np.column_stack([reach[:, 0] + i * parts[:, 0], reach[:, 1] + j * parts[:, 1], parts]) for i in range(4) for j in range(4)])
        points, by_u, by_v = one.points(reach[:, 0] + reach[:, 2] / 2, reach[:, 1] + reach[:, 3] / 2)
        if one.kind == "cone":  # the radius grows along the patch
            by_u = by_u + reach[:, 3] / 2
        elif one.kind == "torus":
            by_u = by_u + one.small * reach[:, 3] / 2
        elif one.kind == "sphere":
            by_u = by_u + one.r * reach[:, 3] / 2
        reach = reach[away(points) - (by_u * reach[:, 2] + by_v * reach[:, 3]) / 2 <= limit]
        if not len(reach):
            return True
        if len(reach) > MOST_PATCHES:
            return False
    return False


def pieces(body):
    """The number of the solid that each face belongs to. A gap between two loose pieces is not a wall."""
    solids = body.shape.Solids()
    if len(solids) < 2:
        return [0] * len(body.faces)
    table = {}
    for number, solid in enumerate(solids):
        for face in solid.Faces():
            table.setdefault(face.hashCode(), []).append((face, number))
    return [next((n for other, n in table.get(face.hashCode(), ()) if other.isSame(face)), -1) for face in body.faces]


def crossing(shape, seconds=5.0):
    """The middle of a place where two loose pieces of one body run into each other. Returns (place or None, all pairs were looked at)."""
    solids, end = shape.Solids(), time.perf_counter() + seconds
    boxes = np.array([(b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax) for b in (s.BoundingBox() for s in solids)])
    for a in range(len(solids) - 1):
        near = (boxes[a, :3] < boxes[a + 1:, 3:] - 1e-6).all(axis=1) & (boxes[a + 1:, :3] < boxes[a, 3:] - 1e-6).all(axis=1)
        for b in (np.nonzero(near)[0] + a + 1).tolist():
            if time.perf_counter() > end:
                return None, False
            shared = solids[a].intersect(solids[b])
            if shared.Solids() and shared.Volume() > 1e-6:
                return shared.Center().toTuple(), True
    return None, True


def thinnest(body, known=None, seconds=5.0):
    """The smallest distance under THIN between faces that are not neighbours, where this step made one of them.
    Returns ((distance, place) or None, everything was looked at)."""
    old = {}
    for face in known.faces if known else ():
        old.setdefault(face.hashCode(), []).append(face)
    new = [i for i, face in enumerate(body.faces) if not any(face.isSame(other) for other in old.get(face.hashCode(), ()))]
    boxes, end = np.array([info["box"] for info in body.infos]), time.perf_counter() + seconds
    piece = pieces(body)
    corners, simple, best, fresh = {}, {}, None, set(new)

    def around(index):
        if index not in corners:
            corners[index] = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(body.faces[index].wrapped, TopAbs_VERTEX, corners[index])
        return corners[index]

    def neighbours(a, b):
        few, many = sorted((around(a), around(b)), key=lambda points: points.Extent())
        return any(many.Contains(few.FindKey(i)) for i in range(1, few.Extent() + 1))

    def surface(index):
        if index not in simple:
            simple[index] = Simple(body.faces[index], body.infos[index]) if body.infos[index]["kind"] in Simple.KINDS else None
        return simple[index]
    for a in new:
        apart = np.maximum(0, np.maximum(boxes[a, :3] - boxes[:, 3:], boxes[:, :3] - boxes[a, 3:]))
        for b in np.nonzero((apart * apart).sum(axis=1) < THIN * THIN)[0].tolist():
            if b == a or b in fresh and b < a or piece[a] != piece[b] or neighbours(a, b):
                continue
            one, two = surface(a), surface(b)
            if one and one.clear_of(boxes[b], THIN) or two and two.clear_of(boxes[a], THIN):
                continue
            if one and surely_apart(one, two.away if two else lambda p, box=boxes[b]: outside(p, box), THIN) \
                    or two and not one and surely_apart(two, lambda p, box=boxes[a]: outside(p, box), THIN):
                continue
            if time.perf_counter() > end:
                return best, False
            measured = BRepExtrema_DistShapeShape(body.faces[a].wrapped, body.faces[b].wrapped)
            if measured.IsDone() and measured.Value() < (best[0] if best else THIN):
                best = measured.Value(), tuple((_array(measured.PointOnShape1(1)) + _array(measured.PointOnShape2(1))) / 2)
    return best, True
