"""2D geometric constraint solver for sketches.

Points carry the unknowns. Lines join two points; circles and arcs have a
centre point and a radius unknown. The solver reports remaining freedom and
conflicts instead of silently accepting an approximate sketch.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.optimize import least_squares

KINDS = ("coincident", "horizontal", "vertical", "parallel", "perpendicular", "equal", "tangent",
         "distance", "distance_x", "distance_y", "angle", "radius", "diameter", "concentric",
         "midpoint", "symmetric", "point_on", "fix")


class SketchError(ValueError):
    pass


def solve(points, lines=None, circles=None, constraints=None, tolerance=1e-7):
    """points {id:[x,y]}, lines {id:[p,q]}, circles {id:{center,radius}}.

    An arc is a circle whose optional start/end points are held on it.
    Values in ``constraints`` are already numbers. Returns solved coordinates,
    radii, remaining degrees of freedom and redundant constraint count.
    """
    lines, circles, constraints = lines or {}, circles or {}, constraints or []
    pids, cids = list(points), list(circles)
    pi = {p: 2 * i for i, p in enumerate(pids)}
    ci = {c: 2 * len(pids) + i for i, c in enumerate(cids)}
    x0 = np.array([*(float(v) for p in pids for v in points[p]),
                   *(float(circles[c]["radius"]) for c in cids)])
    size = max(1.0, float(np.ptp(x0[: 2 * len(pids)])) if len(pids) else 1.0)

    def P(x, name):
        if name not in pi:
            raise SketchError(f"The sketch has no point '{name}'.")
        return x[pi[name]: pi[name] + 2]

    def D(x, name):
        if name not in lines:
            raise SketchError(f"The sketch has no line '{name}'.")
        a, b = lines[name]
        return P(x, b) - P(x, a)

    def unit(v):
        n = math.hypot(*v)
        if n < 1e-12:
            raise SketchError("A sketch line has zero length.")
        return v / n

    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    def radius(x, name):
        if name not in ci:
            raise SketchError(f"The sketch has no circle or arc '{name}'.")
        return x[ci[name]]

    def residual(x, c):
        kind, of = c["kind"], c["of"]
        value = c.get("value")
        if kind == "coincident":
            return (P(x, of[0]) - P(x, of[1])) / size
        if kind == "horizontal":
            return [D(x, of[0])[1] / size]
        if kind == "vertical":
            return [D(x, of[0])[0] / size]
        if kind == "parallel":
            return [cross(unit(D(x, of[0])), unit(D(x, of[1])))]
        if kind == "perpendicular":
            return [float(np.dot(unit(D(x, of[0])), unit(D(x, of[1]))))]
        if kind == "equal":
            if of[0] in lines:
                return [(math.hypot(*D(x, of[0])) - math.hypot(*D(x, of[1]))) / size]
            return [(radius(x, of[0]) - radius(x, of[1])) / size]
        if kind == "tangent":
            line, other = (of if of[0] in lines else of[::-1])
            if line in lines:
                a = P(x, lines[line][0])
                offset = cross(unit(D(x, line)), P(x, circles[other]["center"]) - a)
                return [(abs(offset) - radius(x, other)) / size]
            gap = math.hypot(*(P(x, circles[of[0]]["center"]) - P(x, circles[of[1]]["center"])))
            r1, r2 = radius(x, of[0]), radius(x, of[1])
            inner = c.get("inside", False)
            return [(gap - (abs(r1 - r2) if inner else r1 + r2)) / size]
        if kind == "distance":
            if len(of) == 1:
                return [(math.hypot(*D(x, of[0])) - value) / size]
            if of[1] in lines:
                a = P(x, lines[of[1]][0])
                return [(abs(cross(unit(D(x, of[1])), P(x, of[0]) - a)) - value) / size]
            return [(math.hypot(*(P(x, of[0]) - P(x, of[1]))) - value) / size]
        if kind in ("distance_x", "distance_y"):
            axis = 0 if kind == "distance_x" else 1
            return [(P(x, of[1])[axis] - P(x, of[0])[axis] - value) / size]
        if kind == "angle":
            a, b = unit(D(x, of[0])), unit(D(x, of[1]))
            delta = math.atan2(cross(a, b), float(np.dot(a, b))) - math.radians(value)
            return [math.atan2(math.sin(delta), math.cos(delta))]
        if kind == "radius":
            return [(radius(x, of[0]) - value) / size]
        if kind == "diameter":
            return [(2 * radius(x, of[0]) - value) / size]
        if kind == "concentric":
            return (P(x, circles[of[0]]["center"]) - P(x, circles[of[1]]["center"])) / size
        if kind == "midpoint":
            a, b = lines[of[1]]
            return (P(x, of[0]) - (P(x, a) + P(x, b)) / 2) / size
        if kind == "symmetric":
            axis = unit(D(x, of[2]))
            a, b, o = P(x, of[0]), P(x, of[1]), P(x, lines[of[2]][0])
            return [float(np.dot(b - a, axis)) / size, cross(axis, (a + b) / 2 - o) / size]
        if kind == "point_on":
            if of[1] in lines:
                return [cross(unit(D(x, of[1])), P(x, of[0]) - P(x, lines[of[1]][0])) / size]
            return [(math.hypot(*(P(x, of[0]) - P(x, circles[of[1]]["center"]))) - radius(x, of[1])) / size]
        if kind == "fix":
            return (P(x, of[0]) - np.array(c.get("at", points[of[0]]), float)) / size
        raise SketchError(f"Unknown sketch constraint: {kind}")

    rules = list(constraints)
    for name, circle in circles.items():
        for end in ("start", "end"):
            if circle.get(end):
                rules.append({"kind": "point_on", "of": [circle[end], name], "implicit": True})
    if not rules:
        free = len(x0)
        return {"points": {p: list(P(x0, p)) for p in pids},
                "radii": {c: float(radius(x0, c)) for c in cids}, "freedom": free, "redundant": 0}

    def system(x):
        return np.concatenate([np.atleast_1d(np.asarray(residual(x, c), float)) for c in rules])

    result = least_squares(system, x0, xtol=1e-14, ftol=1e-14, gtol=1e-14, max_nfev=400)
    worst = np.abs(result.fun)
    if worst.max() > tolerance:
        at, culprit = 0, rules[0]
        index = int(worst.argmax())
        for rule in rules:
            count = len(np.atleast_1d(np.asarray(residual(result.x, rule), float)))
            if at <= index < at + count:
                culprit = rule
                break
            at += count
        raise SketchError("The sketch dimensions conflict. The rule that cannot be met is: "
                          f"{culprit['kind']} on {', '.join(culprit['of'])}"
                          + (f" = {culprit['value']:g}" if culprit.get("value") is not None else ""))
    if any(result.x[ci[c]] <= 0 for c in cids):
        raise SketchError("A circle or arc would need a zero or negative radius.")
    rank = int(np.linalg.matrix_rank(result.jac, tol=1e-7)) if len(result.jac) else 0
    x = result.x
    return {"points": {p: [float(v) for v in P(x, p)] for p in pids},
            "radii": {c: float(x[ci[c]]) for c in cids},
            "freedom": len(x) - rank, "redundant": len(result.fun) - rank}
