"""Judge the hard tests (fixtures/hard-tests.json) without using the numbers of the app.

  python scripts/local/hard_checks.py parts    design.step                 parts, sizes and overlaps
  python scripts/local/hard_checks.py cycloid  design.step --pins 11 --torque 120
  python scripts/local/hard_checks.py planetary --teeth 30 40 110 --planets 4 --module 2 --face 70
  python scripts/local/hard_checks.py gear     --watt 14914 --rpm 388.9 --teeth 16 72 --module 4.233 --face 50.8
  python scripts/local/hard_checks.py vessel   --shell 1.6 --tube 2.5
  python scripts/local/hard_checks.py frame    tubes.json                  [[[x,y,z],[x,y,z]], ...] and load points
  python scripts/local/hard_checks.py self                                 compare the formulas with published answers

It needs a Python with CadQuery and SciPy, for example the one that runs the local CAD engine.
Gear and vessel formulas are simplified AGMA, ASME VIII-1 and TEMA: good for a verdict, not for a certificate.
"""
import argparse
import itertools
import json
import re
from math import cos, pi, radians, sin, sqrt

import numpy as np

STEEL, SHEAR, DENSITY = 206000.0, 79000.0, 7.85e-6


# ---- gears -----------------------------------------------------------------
def geometry_factor(teeth):
    """AGMA bending geometry factor, 20 degrees, full depth."""
    points = [(12, .21), (14, .245), (16, .27), (18, .30), (20, .325), (24, .35), (30, .375), (40, .395), (72, .41), (200, .44)]
    return float(np.interp(teeth, *zip(*points)))


def gear(rpm, z1, z2, module, face, surface, bending, watt=None, force=None, hours=12000, quality=7, spread=1.21, internal=False, meshes=1):
    """Safety factors of gear 1. `surface` and `bending` are the allowed stresses in MPa."""
    d = z1 * module
    speed = pi * d / 1000 * rpm / 60
    force = force or 2000 * watt / (rpm * 2 * pi / 60) / d
    b = .25 * (12 - quality) ** (2 / 3)
    a = 50 + 56 * (1 - b)
    dynamic = ((a + sqrt(200 * speed)) / a) ** b
    ratio = z2 / z1
    shape = cos(radians(20)) * sin(radians(20)) / 2 * ratio / (ratio - 1 if internal else ratio + 1)
    contact = 191 * sqrt(force * dynamic * spread / (d * face * shape))
    root = force * dynamic * spread / (face * module * geometry_factor(z1))
    cycles = hours * 60 * rpm * meshes
    life = 1.4488 * cycles ** -.023 if cycles > 1e7 else 2.466 * cycles ** -.056
    return {"force N": force, "contact MPa": contact, "surface safety": surface * life / contact,
            "root MPa": root, "bending safety": bending * 1.3558 * cycles ** -.0178 / root}


def planetary(sun, planet, ring, planets, module, face, watt=236000, rpm=1622, surface=1896, bending=517, hours=3000):
    share = {3: 1.05, 4: 1.15, 5: 1.25}.get(planets, 1.35)  # planets never carry exactly the same load
    carrier = rpm / (1 + ring / sun)
    torque = watt / (rpm * 2 * pi / 60)
    out = watt / (carrier * 2 * pi / 60)
    force = 2000 * torque / (sun * module) / planets * share
    use = dict(module=module, face=face, surface=surface, force=force, hours=hours, quality=11, spread=1.25)
    turn = (rpm - carrier) * sun / planet
    a = gear(rpm - carrier, sun, planet, bending=bending, meshes=planets, **use)
    b = gear(turn, planet, sun, bending=.7 * bending, **use)  # a planet tooth is bent both ways
    return {"carrier rpm": carrier, "ring = sun + 2 planet": ring == sun + 2 * planet, "assembly number": (sun + ring) / planets,
            "gap between planets mm": 2 * module * (sun + planet) / 2 * sin(pi / planets) - module * (planet + 2),
            "torque Nm (sun, carrier, ring)": [round(x) for x in (torque, out, out - torque)], "bearing load N": 2 * force,
            "sun": a, "planet bending safety": b["bending safety"]}


# ---- pressure vessel --------------------------------------------------------
def vessel(shell, tube, inside=787.4, stress=100.6, joint=.8, corrosion=3, pitch=31.75, tube_od=25.4, gasket=810):
    """Smallest walls in mm, corrosion included."""
    def wall(p):
        return p * inside / 2 / (stress * joint - .6 * p) + corrosion

    def head(p):  # 6 percent knuckle, welded without a joint
        return p * inside * .25 * (3 + sqrt(1 / .06)) / (2 * stress - .2 * p) + corrosion
    left = 1 - .785 / (pitch / tube_od) ** 2
    return {"shell": wall(shell), "channel": wall(tube), "head": head(tube),
            "tubesheet": gasket / 3 * sqrt(max(shell, tube) / (left * stress)) + corrosion}


# ---- cycloid ----------------------------------------------------------------
def cycloid_stress(circle, pin, e, pins, face, torque):
    """Highest contact stress on a ring pin in MPa. Two discs, 55 percent of the torque on the worse one."""
    k, worst = e * pins / circle, 0
    for start in np.linspace(0, 2 * pi / pins, 40):
        a = (start + 2 * pi * np.arange(pins) / pins) % (2 * pi)
        a = a[(a > 1e-3) & (a < pi - 1e-3)]  # only this half can push
        s = 1 + k * k - 2 * k * np.cos(a)
        arm = e * pins * np.sin(a) / np.sqrt(s)
        force = torque * 550 * arm / (arm ** 2).sum()
        radius = circle * s ** 1.5 / (k * (pins + 1) * np.cos(a) - (1 + pins * k * k))  # of the pin centre path
        curve = np.clip(1 / pin + 1 / (-radius - pin), 0, None)
        worst = max(worst, (.418 * np.sqrt(force * STEEL * curve / face)).max())
    return worst


def cycloid(path, pins, torque):
    import cadquery  # noqa: F401  (gives the shapes their methods)
    parts = read(path)
    ring = [s for n, s in parts if re.search("pin", n, re.I) and not re.search("out|ring$|housing", n, re.I) and len(s.Faces()) < 8]
    where = np.array([[s.Center().x, s.Center().y] for s in ring])
    box = ring[0].BoundingBox()
    circle, pin, phase = np.hypot(*where.T).mean(), min(box.xlen, box.ylen) / 2, np.arctan2(where[0][1], where[0][0])
    print(f"ring pins {len(ring)}, circle radius {circle:.3f}, pin radius {pin:.3f}")
    for name, solid in parts:
        if not re.search("^disc|cycloid", name, re.I):
            continue
        face = max((f for f in solid.Faces() if f.geomType() == "PLANE" and abs(f.normalAt().z) > .99), key=lambda f: f.Area())
        edge = np.array([(q.x, q.y) for x in face.outerWire().Edges() for q in x.positions(np.linspace(0, 1, max(12, int(x.Length() / .05))))])
        middle = np.array([solid.Center().x, solid.Center().y])
        e, own = np.hypot(*middle), edge - middle
        angle, radius = np.arctan2(own[:, 1], own[:, 0]), np.hypot(*own.T)
        order = np.argsort(angle)
        wave = np.interp(np.linspace(-pi, pi, 720, endpoint=False), angle[order], radius[order])
        lobes = int(np.argmax(np.abs(np.fft.rfft(wave))[1:])) + 1
        fixed = circle * np.c_[np.cos(2 * pi * np.arange(pins) / pins + phase), np.sin(2 * pi * np.arange(pins) / pins + phase)]
        gaps = []
        for turn in np.linspace(0, 2 * pi, 90, endpoint=False):  # one full turn of the input
            back, now = -turn / (pins - 1), np.arctan2(middle[1], middle[0]) + turn
            moved = own @ np.array([[cos(back), sin(back)], [-sin(back), cos(back)]]) + e * np.array([cos(now), sin(now)])
            gaps.append(np.sqrt(((moved[:, None] - fixed[None]) ** 2).sum(2)).min(0).min() - pin)
        thick = solid.BoundingBox().zlen
        print(f"{name}: {lobes} lobes, eccentricity {e:.3f}, smallest gap over one turn {min(gaps):.4f} to {max(gaps):.4f} mm, "
              f"pin contact stress {cycloid_stress(circle, pin, e, pins, thick, torque):.0f} MPa")


# ---- tube frame ---------------------------------------------------------------
class Frame:
    """Straight beams with rigid joints. `split` pieces per tube, so buckling between joints is seen too."""

    def __init__(self, tubes, od=25.4, wall=3.05, split=6, tolerance=15.0):
        bore = od - 2 * wall
        self.area, self.inertia, self.half = pi / 4 * (od ** 2 - bore ** 2), pi / 64 * (od ** 4 - bore ** 4), od / 2
        self.points, self.beams = [], []
        tubes = [(np.array(a, float), np.array(b, float)) for a, b in tubes]
        ends = [e for t in tubes for e in t]
        for a, b in tubes:
            d, cuts = b - a, {0.0, 1.0}
            length = np.linalg.norm(d)
            for e in ends:  # a tube that ends on this one makes a joint here
                u = np.dot(e - a, d) / length ** 2
                if 0 < u < 1 and np.linalg.norm(a + u * d - e) < tolerance:
                    cuts.add(u)
            cuts = sorted(cuts)
            cuts = [0.0] + [x for x, y in zip(cuts[1:], cuts) if (x - y) * length > tolerance]
            cuts[-1] = 1.0
            for x, y in zip(cuts, cuts[1:]):
                spots = [self.node(a + (x + (y - x) * k / split) * d, tolerance) for k in range(split + 1)]
                self.beams += [p for p in zip(spots, spots[1:]) if p[0] != p[1]]
        self.points = np.array(self.points)

    def node(self, p, tolerance):
        for i, q in enumerate(self.points):
            if np.linalg.norm(q - p) < tolerance:
                return i
        self.points.append(p)
        return len(self.points) - 1

    def near(self, p):
        return int(np.argmin(np.linalg.norm(self.points - np.array(p), axis=1)))

    def pieces(self):
        import scipy.sparse as sp
        links = sp.coo_matrix((np.ones(len(self.beams)), tuple(zip(*self.beams))), shape=(len(self.points),) * 2)
        return sp.csgraph.connected_components(links, False)[0]

    def turn(self, a, b):
        x = self.points[b] - self.points[a]
        length = np.linalg.norm(x)
        x = x / length
        y = np.cross([0, 0, 1.0] if abs(x[2]) < .9 else [0, 1.0, 0], x)
        y /= np.linalg.norm(y)
        return length, np.kron(np.eye(4), np.array([x, y, np.cross(x, y)]))

    def stiffness(self, length, push=None):
        k = np.zeros((12, 12))
        if push is None:
            for i, j, v in ((0, 6, STEEL * self.area / length), (3, 9, SHEAR * 2 * self.inertia / length)):
                k[i, i] += v
                k[j, j] += v
                k[i, j] = k[j, i] = -v
        ll = length * length
        for u, r, s in ((1, 5, length), (2, 4, -length)):
            m = (STEEL * self.inertia / length ** 3 * np.array([[12, 6 * s, -12, 6 * s], [6 * s, 4 * ll, -6 * s, 2 * ll], [-12, -6 * s, 12, -6 * s], [6 * s, 2 * ll, -6 * s, 4 * ll]])
                 if push is None else push / (30 * length) * np.array([[36, 3 * s, -36, 3 * s], [3 * s, 4 * ll, -3 * s, -ll], [-36, -3 * s, 36, -3 * s], [3 * s, -ll, -3 * s, 4 * ll]]))
            k[np.ix_([u, r, u + 6, r + 6], [u, r, u + 6, r + 6])] += m
        return k

    def whole(self, pushes=None):
        import scipy.sparse as sp
        rows, columns, values = [], [], []
        for i, (a, b) in enumerate(self.beams):
            length, t = self.turn(a, b)
            grid = np.meshgrid(*[np.r_[a * 6:a * 6 + 6, b * 6:b * 6 + 6]] * 2, indexing="ij")
            rows.append(grid[0].ravel())
            columns.append(grid[1].ravel())
            values.append((t.T @ self.stiffness(length, None if pushes is None else pushes[i]) @ t).ravel())
        n = 6 * len(self.points)
        return sp.csr_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(columns))), shape=(n, n))

    def solve(self, loads, held, buckling=False):
        import scipy.sparse.linalg as sl
        n = 6 * len(self.points)
        force, moved = np.zeros(n), np.zeros(n)
        for i, f in loads:
            force[6 * i:6 * i + 3] += f
        free = np.setdiff1d(np.arange(n), [6 * i + k for i in held for k in range(6)])
        k = self.whole()[free][:, free].tocsc()
        moved[free] = sl.spsolve(k, force[free])
        stress, pushes = [], []
        for a, b in self.beams:
            length, t = self.turn(a, b)
            f = self.stiffness(length) @ t @ moved[np.r_[a * 6:a * 6 + 6, b * 6:b * 6 + 6]]
            pushes.append(f[6])
            stress.append(max(np.hypot(abs(f[o]) / self.area + np.hypot(f[o + 4], f[o + 5]) * self.half / self.inertia,
                                       1.732 * abs(f[o + 3]) * self.half / 2 / self.inertia) for o in (0, 6)))
        worst = int(np.argmax(stress))
        out = {"stress": stress[worst], "at": self.points[self.beams[worst][0]].round().tolist(), "moved": moved.reshape(-1, 6)[:, :3]}
        if buckling:
            soft = -self.whole(pushes)[free][:, free].tocsc()
            out["buckling"] = 1 / max(sl.eigsh(soft, k=3, M=k, which="LA", return_eigenvectors=False))
        return out


def frame(path, mass=270):
    """The file holds `tubes` and the points `nose`, `rear`, `low`, `top`, `side`, `hub` and `helmet`."""
    data = json.load(open(path))
    tubes, g = data["tubes"], mass * 9.81
    f = Frame(tubes)
    length = sum(np.linalg.norm(np.subtract(a, b)) for a, b in tubes)
    print(f"{len(tubes)} tubes, {length / 1000:.1f} m, {length * f.area * DENSITY:.1f} kg, separate pieces: {f.pieces()}")

    def spread(points, load):
        return [(f.near(p), np.array(load) / len(points)) for p in points]
    away = [p for p in data["low"] if p[1] * data["side"][0][1] < 0]
    others = [p for p in data["low"] if f.near(p) != f.near(data["hub"])]
    for name, loads, held in (("front 5 g", spread(data["nose"], (-5 * g, 0, 0)), data["rear"]),
                              ("rear 4 g", spread(data["rear"], (4 * g, 0, 0)), [p for p in data["low"] if p not in data["rear"]]),
                              ("side 4 g", spread(data["side"], (0, -np.sign(data["side"][0][1]) * 4 * g, 0)), away),
                              ("rollover 6 g", spread(data["top"], (0, 0, -6 * g)), data["low"]),
                              ("bump 3.5 g", spread([data["hub"]], (0, 0, 3.5 * g)), others)):
        r = f.solve(loads, [f.near(p) for p in held], name.startswith("rollover"))
        helmet = max(np.linalg.norm(r["moved"][f.near(p)]) for p in data["helmet"])
        print(f"{name:12s} stress {r['stress']:6.0f} MPa at {r['at']}, helmet area moves {helmet:.2f} mm" + (f", buckling factor {r['buckling']:.2f}" if "buckling" in r else ""))


# ---- solids -------------------------------------------------------------------
def read(path):
    """[(name, solid)] of a STEP file, each in its place."""
    import cadquery as cq
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool as Tool
    document, reader, found = TDocStd_Document(TCollection_ExtendedString("x")), STEPCAFControl_Reader(), []
    reader.SetNameMode(True)
    if reader.ReadFile(path) != 1:
        raise SystemExit(f"{path} is not a readable STEP file.")
    reader.Transfer(document)

    def name(label):
        text = TDataStd_Name()
        return text.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), text) else ""

    def walk(label, place, called):
        if Tool.IsReference_s(label):
            target = TDF_Label()
            Tool.GetReferredShape_s(label, target)
            return walk(target, place.Multiplied(Tool.GetLocation_s(label)), name(label) or called)
        if Tool.IsAssembly_s(label):
            inside = TDF_LabelSequence()
            Tool.GetComponents_s(label, inside)
            for i in range(1, inside.Length() + 1):
                walk(inside.Value(i), place, called)
            return None
        return found.append((called or name(label), cq.Shape.cast(Tool.GetShape_s(label).Moved(place))))
    top = TDF_LabelSequence()
    XCAFDoc_DocumentTool.ShapeTool_s(document.Main()).GetFreeShapes(top)
    for i in range(1, top.Length() + 1):
        walk(top.Value(i), TopLoc_Location(), name(top.Value(i)))
    return found


def parts(path, least=1.0):
    found = read(path)
    boxes = [s.BoundingBox() for _, s in found]
    for (name, solid), b in zip(found, boxes):
        print(f"{name[:36]:36s} solids {len(solid.Solids()):4d}  volume {solid.Volume():12.0f}  size {b.xlen:8.2f} {b.ylen:8.2f} {b.zlen:8.2f}  at {b.center.x:8.2f} {b.center.y:8.2f} {b.center.z:8.2f}")
    print("whole size", *(round(max(getattr(b, a + "max") for b in boxes) - min(getattr(b, a + "min") for b in boxes), 2) for a in "xyz"))
    for (i, a), (j, b) in itertools.combinations(enumerate(boxes), 2):
        if all(getattr(a, x + "min") < getattr(b, x + "max") - .01 and getattr(b, x + "min") < getattr(a, x + "max") - .01 for x in "xyz"):
            volume = found[i][1].intersect(found[j][1]).Volume()
            if volume > least:
                print(f"OVERLAP {found[i][0]} / {found[j][0]}: {volume:.1f} mm3")


def self_test():
    """The same formulas on problems with a published or exact answer."""
    rows = []
    for name, rpm, z, face, surface, bend, book in (("Shigley 18 gear 4", 388.9, (16, 72), 50.8, 1551, 448, (1.25, 1.52)),):
        got = gear(rpm, *z, 25.4 / 6, face, surface, bend, watt=14914)
        rows += [(name + " surface", got["surface safety"], book[0]), (name + " bending", got["bending safety"], book[1])]
    column = Frame([[(0, 0, 0), (0, 0, 1000)]], split=8)
    top, foot = column.near((0, 0, 1000)), column.near((0, 0, 0))
    rows.append(("Euler column", column.solve([(top, (0, 0, -1000))], [foot], True)["buckling"], pi ** 2 * STEEL * column.inertia / 4e9))
    rows.append(("Bent beam", column.solve([(top, (100, 0, 0))], [foot])["stress"], 1e5 * column.half / column.inertia))
    planet = planetary(27, 36, 99, 3, 2.5, 40)
    rows.append(("OH-58 carrier speed", planet["carrier rpm"], 347.5))
    bad = 0
    for name, got, known in rows:
        good = abs(got / known - 1) < .08
        bad += not good
        print(f"{'ok ' if good else 'BAD'} {name}: {got:.3f}, known {known:.3f}")
    raise SystemExit(bad)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["parts", "cycloid", "planetary", "gear", "vessel", "frame", "self"])
    p.add_argument("file", nargs="?")
    p.add_argument("--teeth", type=int, nargs="+")
    for name, kind, value in (("pins", int, 11), ("planets", int, 3), ("torque", float, 120), ("module", float, 2), ("face", float, 40), ("watt", float, 14914),
                              ("rpm", float, 1750), ("surface", float, 1551), ("bending", float, 448), ("shell", float, .38), ("tube", float, .38)):
        p.add_argument("--" + name, type=kind, default=value)
    a = p.parse_args()
    if a.what in ("parts", "cycloid", "frame"):
        if not a.file:
            p.error("Give the file to check.")
        parts(a.file) if a.what == "parts" else frame(a.file) if a.what == "frame" else cycloid(a.file, a.pins, a.torque)
    elif a.what == "self":
        self_test()
    else:
        found = (planetary(*a.teeth, a.planets, a.module, a.face) if a.what == "planetary" else vessel(a.shell, a.tube) if a.what == "vessel"
                 else gear(a.rpm, *a.teeth, a.module, a.face, a.surface, a.bending, watt=a.watt))
        print(json.dumps(found, indent=2, default=lambda x: round(float(x), 3)))


if __name__ == "__main__":
    main()
