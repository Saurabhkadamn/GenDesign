"""Engineering studies on the design: strength, vibration, buckling and heat.

Every study is solved at two resolutions. A result is called reliable only if
refining the grid barely changes it; otherwise the report says so.
"""

from __future__ import annotations

import base64
import json
import math

import numpy as np

import cut_cells as fem
from feature_engine import FeatureError, material_of
from interop import triangulate
from topology import direction, select

QUALITY = {"fast": 2500, "normal": 9000, "fine": 26000}
GRAVITY = 9806.65
STUDIES = {"static": "Strength", "modal": "Vibration", "buckling": "Buckling", "thermal": "Heat"}


def _faces(engine, item, refs):
    body = engine.bodies[item["body"]]
    found = []
    for ref in refs:
        for index in select(body, engine.resolve_ref(ref), "face"):
            if index not in found:
                found.append(index)
    return found


class Study:
    def __init__(self, engine, spec, items, cells):
        self.engine, self.spec, self.items = engine, spec, items
        self.index = {i["id"]: n for n, i in enumerate(items)}
        self.materials = []
        for item in items:
            settings = next((b for b in engine.model.get("bodies", []) if b["id"] == item["body"]), {})
            material = material_of(settings)
            need = ["youngMPa", "poisson"] if spec["type"] != "thermal" else ["conductivityWmK"]
            if spec["type"] == "modal" or any(load["type"] in ("gravity", "spin") for load in spec.get("loads", [])):
                need.append("densityKgM3")
            missing = [n for n in need if (material or {}).get(n) is None]
            if missing:
                raise FeatureError(f"Choose a material for '{item['name']}' first"
                                   + (f" (missing {', '.join(missing)})." if material else "."))
            self.materials.append(material)
        self.meshes = [triangulate(i["shape"], None, 0.2) for i in items]
        self._grid(cells)

    def _grid(self, cells):
        low = np.min([v.min(0) for v, _, _ in self.meshes], 0)
        high = np.max([v.max(0) for v, _, _ in self.meshes], 0)
        span, solid = high - low, sum(abs(_volume(v, t)) for v, t, _ in self.meshes)
        skin = sum(_area(v, t) for v, t, _ in self.meshes)
        # aim for the wanted number of filled cells; cells near the surface are only partly filled
        h = (solid / cells) ** (1 / 3)
        for _ in range(20):
            if (solid + 0.5 * skin * h) / h**3 > cells:
                h *= 1.08
        counts = np.maximum(1, np.round(span / h).astype(int))
        counts = np.where((counts == 1), 2, counts)
        while np.prod(counts.astype(float)) > 400_000:
            counts = np.maximum(2, (counts * 0.93).astype(int))
        size = span / counts
        self.wall = 2 * solid / skin
        self.surfaces = []
        for v, t, ranges in self.meshes:
            face = np.concatenate([np.full(c, i) for i, (_, c) in enumerate(ranges)])
            self.surfaces.append(fem.Surface(v, t, face, low, size, counts))
        self.grid = fem.Grid(self.surfaces, low, size, counts, 5 if self.spec["type"] == "buckling" else 4)
        self.grid_error = self.grid.volume / solid - 1

    # ---- inputs ---------------------------------------------------------
    def value(self, item, key, default=None):
        raw = item.get(key, default)
        if raw is None:
            raise FeatureError(f"The {item['type']} needs a value for '{key}'.")
        return self.engine.number(raw, key)

    def vector(self, item, key, default=None):
        raw = item.get(key, default)
        if isinstance(raw, str):
            return np.array(direction(raw))
        if raw is None:
            raise FeatureError(f"The {item['type']} needs '{key}'.")
        return np.array(self.engine.vector(raw, 3, key))

    def where(self, item):
        part = item.get("part") or (self.items[0]["id"] if len(self.items) == 1 else None)
        if part not in self.index:
            raise FeatureError(f"Say which part the {item['type']} is on.")
        number = self.index[part]
        if not item.get("faces"):
            raise FeatureError(f"Choose at least one face for the {item['type']}.")
        return number, _faces(self.engine, self.items[number], item["faces"])

    def elastic_pair(self, n):
        return self.materials[n]["youngMPa"], self.materials[n]["poisson"]

    # ---- supports and loads ---------------------------------------------
    def supports(self, rise=None):
        held, load, reactions = {}, 0, []
        kinds = [f for f in self.spec.get("fixtures", []) if f["type"] in ("fixed", "slider", "displacement")]
        for item in kinds:
            part, faces = self.where(item)
            target = None
            if item["type"] == "fixed":
                def hold(n):
                    return np.broadcast_to(np.eye(3), (len(n), 3, 3))
            elif item["type"] == "slider":
                def hold(n):
                    return n[:, :, None] * n[:, None, :]
            else:
                raw = item.get("value", [None] * 3)
                mask = np.array([v is not None and v != "" for v in raw], float)
                target = np.array([self.engine.number(v, "Movement") if m else 0 for v, m in zip(raw, mask)])

                def hold(n, mask=mask):
                    return np.broadcast_to(np.diag(mask), (len(n), 3, 3))
            pressure = 0.0
            if rise is not None:
                young, poisson = self.elastic_pair(part)
                pressure = young * self.materials[part].get("expansionPerK6", 0) * 1e-6 / (1 - 2 * poisson) * rise
            extra, f, reaction, area = fem.support(self.grid, part, self.elastic_pair(part), faces, hold, target, pressure)
            for cell, matrix in extra.items():
                held[cell] = held.get(cell, 0) + matrix
            load = load + f
            reactions.append((item, reaction, area))
        return held, load, reactions

    def check_held(self, held):
        """Find ways the whole part could still slide or turn."""
        x = self.grid.xyz - self.grid.xyz.mean(0)
        scale = np.abs(x).max()
        modes = np.zeros((*x.shape, 6))
        for k in range(3):
            modes[:, k, k] = 1
            axis = np.zeros(3)
            axis[k] = 1
            modes[:, :, 3 + k] = np.cross(axis, x) / scale
        total = np.zeros((6, 6))
        for cell, matrix in held.items():
            m = modes[self.grid.conn[cell]].reshape(-1, 6)
            total += m.T @ matrix @ m
        if not held:
            raise FeatureError("Hold the part with at least one support.")
        values, vectors = np.linalg.eigh(total)
        free = vectors[:, values < 1e-7 * values.max()]
        if free.shape[1]:
            names = ("slide along X", "slide along Y", "slide along Z", "turn about X", "turn about Y", "turn about Z")
            weight = np.abs(free).max(1)
            raise FeatureError("The part can still move: " + ", ".join(n for n, w in zip(names, weight) if w > 0.3)
                               + ". Add a support that stops this.")

    def loads(self):
        total, force, moment = np.zeros(self.grid.nodes.shape[0] * 3), np.zeros(3), np.zeros(3)
        for item in self.spec.get("loads", []):
            kind = item["type"]
            if kind in ("force", "moment", "pressure"):
                part, faces = self.where(item)
                if kind == "pressure":
                    p = self.value(item, "value")

                    def traction(x, n, w, p=p):
                        return -p * n
                else:
                    push = self.vector(item, "vector") if kind == "force" else np.zeros(3)
                    twist = self.vector(item, "vector") if kind == "moment" else np.zeros(3)
                    at = self.vector(item, "point") if item.get("point") is not None else None

                    def traction(x, n, w, push=push, twist=twist, at=at):
                        area = w.sum()
                        centre = (x * w[:, None]).sum(0) / area
                        arm = x - centre
                        need = twist + (np.cross(at - centre, push) if at is not None else 0)
                        inertia = np.einsum("n,nij->ij", w, (arm**2).sum(1)[:, None, None] * np.eye(3)
                                            - arm[:, :, None] * arm[:, None, :])
                        turn = np.linalg.lstsq(inertia, need, rcond=1e-9)[0]
                        return push / area + np.cross(turn, arm)
                f, a, b = fem.surface_load(self.grid, part, faces, traction)
                if kind == "moment" and np.linalg.norm(b - self.vector(item, "vector")) > 1e-3 * np.linalg.norm(b) \
                        and np.linalg.norm(a) < 1e-6:
                    raise FeatureError("These faces cannot carry this moment. Choose faces around the axis.")
                total, force, moment = total + f, force + a, moment + b
            elif kind in ("gravity", "spin"):
                densities = [m["densityKgM3"] * 1e-12 for m in self.materials]
                matrix = fem.mass(self.grid, densities)
                matrix.ghost_scale = None
                if kind == "gravity":
                    pull = np.array(direction(item.get("direction", "-Z"))) * self.engine.number(item.get("value", 1), "g") * GRAVITY
                    field = np.broadcast_to(pull, self.grid.xyz.shape)
                else:
                    axis = np.array(direction(item.get("direction", "+Z")))
                    speed = self.value(item, "value") * 2 * math.pi / 60
                    arm = self.grid.xyz - self.vector(item, "point", [0, 0, 0])
                    field = speed**2 * (arm - (arm @ axis)[:, None] * axis)
                f = matrix @ np.ascontiguousarray(field).ravel()
                total = total + f
                force = force + f.reshape(-1, 3).sum(0)
                moment = moment + np.cross(self.grid.xyz, f.reshape(-1, 3)).sum(0)
            elif kind != "temperature":
                raise FeatureError(f"A {STUDIES[self.spec['type']].lower()} study cannot use the load '{kind}'.")
        return total, force, moment

    # ---- results ---------------------------------------------------------
    def view(self, u, stress=True, thermal=None):
        """Values at every corner of the clipped surface, averaged where cells meet."""
        out = []
        for part, surface in enumerate(self.surfaces):
            points = surface.tri.reshape(-1, 3)
            cell = np.repeat(surface.cell, 3, 0)
            index, ok = fem.point_cells(self.grid, cell)
            local = np.clip(points - cell, 0, 1)
            _, first, inverse = np.unique(np.round(points * 1e5).astype(np.int64), axis=0, return_index=True, return_inverse=True)
            inverse = inverse.ravel()
            weight = np.bincount(inverse[ok], minlength=len(first)).astype(float)
            s, d = fem.stress_at(self.grid, part, self.elastic_pair(part), u, index[ok], local[ok],
                                 None if thermal is None else (self.materials[part]["expansionPerK6"] * 1e-6, thermal))

            def mean(values):
                return np.stack([np.bincount(inverse[ok], values[:, k], len(first)) for k in range(values.shape[1])], 1) \
                    / np.maximum(weight, 1)[:, None]
            xyz = points[first] * surface.size + surface.origin
            out.append({"xyz": xyz, "tri": inverse.reshape(-1, 3), "face": surface.face, "move": mean(d),
                        "stress": mean(s) if stress else None, "used": weight > 0})
        return out


def _volume(v, t):
    from interop import mesh_volume
    return mesh_volume(v, t)


def _area(v, t):
    return float(np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1).sum() / 2)


def solve_static(study):
    rise = [load for load in study.spec.get("loads", []) if load["type"] == "temperature"]
    change = sum(study.engine.number(load.get("value"), "Temperature change") for load in rise) if rise else None
    held, extra, reactions = study.supports(change)
    study.check_held(held)
    load, force, moment = study.loads()
    materials = [study.elastic_pair(n) for n in range(len(study.items))]
    heat = None
    if change is not None:
        heat = np.full(len(study.grid.nodes), change)
        load = load + fem.thermal_load(study.grid, materials, [m["expansionPerK6"] * 1e-6 for m in study.materials], heat)
    if not np.any(load) and not np.any(extra):
        raise FeatureError("Add at least one load.")
    operator = fem.with_cells(fem.elastic(study.grid, materials), held)
    multigrid = fem.Multigrid(operator)
    u, info = fem.solve(operator, load + extra, multigrid)
    pushed = [(item, *reaction(u)) for item, reaction, _ in reactions]
    return {"u": u, "info": info, "heat": heat, "force": force, "moment": moment, "reactions": pushed,
            "operator": operator, "multigrid": multigrid}


def static_numbers(study, solution):
    views = study.view(solution["u"], thermal=solution["heat"])
    h = float(np.max(study.grid.size))
    rows, best = [], None
    for part, view in enumerate(views):
        mises = fem.von_mises(view["stress"])
        view["mises"] = mises
        used = view["used"]
        # stress right at a perfectly rigid support is not physical; report it apart
        near = np.zeros(len(mises), bool)
        for item in study.spec.get("fixtures", []):
            number, faces = study.where(item)
            if number == part:
                pts = np.unique(view["tri"][np.isin(view["face"], faces)])
                near[pts] = True
                from scipy.spatial import cKDTree
                near |= cKDTree(view["xyz"][pts]).query(view["xyz"])[0] < 1.5 * h
        clear = used & ~near
        chosen = clear if clear.any() else used
        at = int(np.flatnonzero(chosen)[mises[chosen].argmax()])
        principal = np.linalg.eigvalsh(fem.tensors(view["stress"][[at]]))[0]
        material = study.materials[part]
        brittle = not material.get("yieldMPa")
        limit = material.get("yieldMPa") or material.get("ultimateMPa")
        top = float(np.linalg.eigvalsh(fem.tensors(view["stress"][chosen]))[:, 2].max()) if brittle else float(mises[at])
        rows.append({"part": study.items[part]["id"], "name": study.items[part]["name"], "material": material["name"],
                     "maxStressMPa": float(mises[at]), "maxStressAt": view["xyz"][at].tolist(),
                     "principalMPa": principal.tolist(), "maxStressAtSupportMPa": float(mises[used].max()),
                     "strengthMPa": limit, "strengthBasis": "ultimate, by largest tension" if brittle else "yield, by von Mises",
                     "safetyFactor": float(limit / top) if limit and top > 1e-9 else None,
                     "maxMoveMm": float(np.linalg.norm(view["move"][used], axis=1).max())})
        if best is None or rows[-1]["maxStressMPa"] > best["maxStressMPa"]:
            best = rows[-1]
    factors = [r["safetyFactor"] for r in rows if r["safetyFactor"]]
    return views, {"parts": rows, "maxStressMPa": best["maxStressMPa"], "maxStressAt": best["maxStressAt"],
                   "maxMoveMm": max(r["maxMoveMm"] for r in rows), "safetyFactor": min(factors) if factors else None}


def balance(solution):
    push = sum((r[1] for r in solution["reactions"]), np.zeros(3))
    turn = sum((r[2] for r in solution["reactions"]), np.zeros(3))
    size = max(np.linalg.norm(solution["force"]), max((np.linalg.norm(r[1]) for r in solution["reactions"]), default=0), 1e-12)
    return {"appliedN": solution["force"].tolist(), "supportsN": push.tolist(),
            "error": float(np.linalg.norm(push + solution["force"]) / size),
            "momentErrorNmm": float(np.linalg.norm(turn + solution["moment"])),
            "supports": [{"name": r[0].get("name") or r[0]["type"], "forceN": r[1].tolist()} for r in solution["reactions"]]}


def solve_modal(study, count):
    held, _, _ = study.supports()
    materials = [study.elastic_pair(n) for n in range(len(study.items))]
    stiff = fem.elastic(study.grid, materials)
    weight = fem.mass(study.grid, [m["densityKgM3"] * 1e-12 for m in study.materials])
    free = 0
    try:
        study.check_held(held)
        operator, shift = fem.with_cells(stiff, held), 0.0
    except FeatureError:
        # A part that is free or partly free has zero-frequency motions; shift past them.
        operator = fem.with_cells(stiff, held)
        length = float(np.max(study.grid.size * np.array(study.grid.counts)))
        speed = max(m["youngMPa"] / (m["densityKgM3"] * 1e-12) for m in study.materials)
        shift, free = 0.01 * speed / length**2, 6
        operator = _shifted(operator, weight, shift)
    multigrid = fem.Multigrid(operator)
    values, vectors, error = fem.eigen(operator, weight, count + free, multigrid.cycle, False)
    values = values - shift
    top = max(values.max(), 1e-30)
    moving = values > max(1e-6 * top, 1e-3 * shift)
    values, vectors, error = values[moving][:count], vectors[:, moving][:, :count], error[moving][:count]
    return np.sqrt(values) / 2 / math.pi, vectors, error, int((~moving).sum())


def _shifted(a, b, shift):
    """a + shift*b with the same cell storage (both share the grid and its cut cells)."""
    plain = np.zeros((len(a.special_cells), *b.special.shape[1:]))
    row = np.full(len(a.grid.active), -1)
    row[a.special_cells] = np.arange(len(a.special_cells))
    plain[row[b.special_cells]] = b.special
    for cells, matrix in b.shared:
        plain[row[cells[row[cells] >= 0]]] = matrix
    shared = [(cells, matrix + shift * next(m for c, m in b.shared if cells[0] in c)) for cells, matrix in a.shared]
    return fem.Operator(a.grid, None, a.c, shared, a.special_cells, a.special + shift * plain,
                        [x + shift * y for x, y in zip(a.ghost_scale, b.ghost_scale)])


def solve_buckling(study, count):
    solution = solve_static(study)
    n = len(study.grid.active)
    points = np.array([[.5, .5, .5], [.9, .5, .5], [.1, .5, .5], [.5, .9, .5], [.5, .1, .5], [.5, .5, .9], [.5, .5, .1]])
    fields = []
    for part in range(len(study.items)):
        s, _ = fem.stress_at(study.grid, part, study.elastic_pair(part), solution["u"], np.repeat(np.arange(n), 7),
                             np.tile(points, (n, 1)), None if solution["heat"] is None else
                             (study.materials[part]["expansionPerK6"] * 1e-6, solution["heat"]))
        t = fem.tensors(s).reshape(n, 7, 3, 3)
        slope = [(t[:, 2 * k + 1] - t[:, 2 * k + 2]) / 0.8 for k in range(3)]
        fields.append(np.stack([t[:, 0] - 0.5 * sum(slope), *slope], 1))
    g = fem.geometric(study.grid, fields)
    negative = fem.Operator(study.grid, None, 3, [], g.special_cells, -g.special, None)
    values, vectors, error = fem.eigen(negative, solution["operator"], count, solution["multigrid"].cycle, True)
    good = (values > 1e-12 * max(abs(values).max(), 1e-30)) & (error < 0.5)  # a shape with half its forces wrong is no shape
    if not good.any():
        raise FeatureError("This loading does not press the part in a way that can make it buckle.")
    return 1 / values[good], vectors[:, good], error[good], solution


def solve_thermal(study):
    grid = study.grid
    operator = fem.conduction(grid, [m["conductivityWmK"] for m in study.materials])  # W/mK = mW/mmK
    additions, load, flows, fixed = {}, np.zeros(len(grid.nodes)), [], False
    for item in [*study.spec.get("fixtures", []), *study.spec.get("loads", [])]:
        part, faces = study.where(item)
        xyz, w, _, cell, local = grid.surfaces[part].points(faces)
        index, ok = fem.point_cells(grid, cell)
        w, index = w[ok], index[ok]
        values, _ = fem.basis(local[ok])
        kind = item["type"]
        if kind == "heat":  # total watts into the faces
            power = study.value(item, "value") * 1000
            np.add.at(load, grid.conn[index], values * (w * power / w.sum())[:, None])
            flows.append((item, None, None, None, None, power))
            continue
        if kind == "fixed_temperature":
            film = 400 * study.materials[part]["conductivityWmK"] / float(np.min(grid.size))
            ambient = study.value(item, "value")
        elif kind == "convection":
            film, ambient = study.value(item, "film") * 1e-3, study.value(item, "value")  # W/m2K -> mW/mm2K
            if film <= 0:
                raise FeatureError("The film coefficient must be more than zero.")
        else:
            raise FeatureError(f"A heat study cannot use '{kind}'.")
        fixed = True
        for c in np.unique(index):
            rows = index == c
            v = values[rows]
            additions[int(c)] = additions.get(int(c), 0) + (v * (film * w[rows])[:, None]).T @ v
        np.add.at(load, grid.conn[index], values * (w * film * ambient)[:, None])
        flows.append((item, index, values, w * film, ambient, None))
    if not fixed:
        raise FeatureError("Give at least one face a fixed temperature or cooling air.")
    operator = fem.with_cells(operator, additions)
    t, info = fem.solve(operator, load, tolerance=1e-10)
    rows = []
    for item, index, values, film, ambient, power in flows:
        watts = power / 1000 if power is not None else float(
            (film * (ambient - np.einsum("na,na->n", values, t[grid.conn[index]]))).sum()) / 1000
        rows.append({"name": item.get("name") or item["type"], "watts": watts})
    return t, info, rows


def temperature_views(study, t):
    out = []
    for surface in study.surfaces:
        points, cell = surface.tri.reshape(-1, 3), np.repeat(surface.cell, 3, 0)
        index, ok = fem.point_cells(study.grid, cell)
        _, first, inverse = np.unique(np.round(points * 1e5).astype(np.int64), axis=0, return_index=True, return_inverse=True)
        inverse = inverse.ravel()
        values = np.einsum("na,na->n", fem.basis(np.clip(points - cell, 0, 1)[ok])[0], t[study.grid.conn[index[ok]]])
        count = np.bincount(inverse[ok], minlength=len(first))
        out.append({"xyz": points[first] * surface.size + surface.origin, "tri": inverse.reshape(-1, 3),
                    "field": np.bincount(inverse[ok], values, len(first)) / np.maximum(count, 1), "used": count > 0})
    return out


def pack(array, kind):
    return base64.b64encode(np.ascontiguousarray(array, kind).tobytes()).decode()


def write_view(output, name, title, unit, views, fields, moves=None):
    """Compact binary arrays the web viewer colours and deforms."""
    data = {"title": title, "unit": unit, "parts": []}
    for number, view in enumerate(views):
        data["parts"].append({"positions": pack(view["xyz"], "<f4"), "indices": pack(view["tri"], "<u4"),
                              "fields": {k: pack(f[number], "<f4") for k, f in fields.items()},
                              "moves": [pack(m[number], "<f4") for m in moves or []]})
    (output / name).write_text(json.dumps(data), encoding="utf-8")
    return name


def drift(coarse, fine):
    return abs(fine - coarse) / max(abs(fine), 1e-30)


def verdict(items):
    """Overall answer: failed beats not checked, which beats passed."""
    states = [i["status"] for i in items]
    return "failed" if "failed" in states else "not_checked" if "not_checked" in states or not states else "passed"


def limit(name, actual, wanted, at_least, trusted, unit=""):
    if wanted is None:
        return []
    if actual is None:
        return [{"name": name, "status": "not_checked", "message": "The value is not available."}]
    good = actual >= wanted if at_least else actual <= wanted
    entry = {"name": name, "actual": actual, "limit": wanted, "unit": unit, "rule": ">=" if at_least else "<=",
             "status": "passed" if good else "failed"}
    if good and not trusted:
        entry.update(status="not_checked", message="The value still changes when the grid is refined, so it is not proven yet.")
    return [entry]


def run_study(engine, spec, output):
    from studio import placed
    kind = spec.get("type")
    if kind not in STUDIES:
        raise FeatureError("Choose a strength, vibration, buckling or heat study.")
    everything = placed(engine)
    wanted = spec.get("parts") or [i["id"] for i in everything]
    items = [i for i in everything if i["id"] in wanted]
    if len(items) != len(set(wanted)):
        raise FeatureError("A part in this study no longer exists: " + ", ".join(set(wanted) - {i["id"] for i in items}))
    cells = QUALITY.get(spec.get("quality", "normal"))
    if not cells:
        raise FeatureError("Quality must be fast, normal or fine.")
    limits = {k: engine.number(v, k) for k, v in (spec.get("limits") or {}).items() if v not in (None, "")}
    count = int(engine.number(spec.get("modes", 4), "Number of modes"))
    if not 1 <= count <= 12:
        raise FeatureError("Ask for 1 to 12 modes.")
    try:
        study, rough = Study(engine, spec, items, cells), Study(engine, spec, items, cells / 3.5)
        report, files = {"static": _static, "modal": _modal, "buckling": _buckling, "thermal": _thermal}[kind](
            study, rough, limits, count, output)
    except fem.SolveError as exc:
        raise FeatureError(str(exc)) from None
    h = float(np.max(study.grid.size))
    notes = ["Material is linear and elastic. Material values are typical unless you entered your own.",
             "Movements are small compared with the part."]
    if len(items) > 1:
        notes.append(f"Parts that touch, or are closer than one grid cell ({h:.2g} mm), act as if glued together. "
                     "Bolts, sliding and lifting are not modelled.")
    if h > study.wall:
        report["warnings"].append(f"The grid ({h:.2g} mm) is coarse for the typical wall ({study.wall:.2g} mm). Use a finer quality.")
    if kind == "buckling":
        notes.append("Buckling is for a perfect shape. Real parts buckle earlier, so keep a generous margin.")
    if kind == "thermal":
        notes.append("Steady temperatures; radiation is not included.")
    return {"id": spec.get("id", "study"), "name": spec.get("name") or STUDIES[kind], "type": kind, **report,
            "status": verdict(report["limits"]), "assumptions": notes,
            "solver": {"method": "finite cell, quadratic", "cells": len(study.grid.active), "unknowns": int(len(study.grid.nodes) * (1 if kind == "thermal" else 3)),
                       "cellMm": h, "volumeError": study.grid_error, "coarseCells": len(rough.grid.active)}}, files


def held_under_load(study, views):
    """True when a fixed face lies right behind every load, so the part has nothing to bend.

    A flat face runs on under everything joined to it: holding "the plate" can hold the arms on it too.
    """
    from scipy.spatial import cKDTree

    def points(items):
        found = []
        for item in items:
            part, faces = study.where(item)
            view = views[part]
            found.append(view["xyz"][np.unique(view["tri"][np.isin(view["face"], faces)])])
        return found
    held = points(i for i in study.spec.get("fixtures", []) if i["type"] == "fixed")
    pushed = points(i for i in study.spec.get("loads", []) if i["type"] in ("force", "pressure") and i.get("faces"))
    if not held or not pushed:
        return False
    near = cKDTree(np.concatenate(held))
    return all(np.mean(near.query(p)[0] < 3 * study.wall) > 0.8 for p in pushed)


def _static(study, rough, limits, _count, output):
    solution = solve_static(study)
    views, numbers = static_numbers(study, solution)
    _, before = static_numbers(rough, solve_static(rough))
    change = {"stress": drift(before["maxStressMPa"], numbers["maxStressMPa"]), "move": drift(before["maxMoveMm"], numbers["maxMoveMm"])}
    trusted_stress, trusted_move = change["stress"] < 0.10, change["move"] < 0.05
    warnings = []
    if not trusted_stress:
        warnings.append(f"The highest stress changed by {change['stress']:.0%} when the grid was refined. "
                        "A sharp inside corner gives this. Add a small round there, or use a finer quality.")
    even = balance(solution)
    if even["error"] > 1e-3:
        warnings.append("Loads and support forces do not balance, so do not use this result.")
        trusted_stress = trusted_move = False
    if held_under_load(study, views):
        warnings.append("The held face lies right behind the load, so the part cannot bend and this says little about its strength. "
                        "A support holds the whole face, and a flat face runs on under everything joined to it. "
                        "Hold the screw holes or a smaller face instead.")
        trusted_stress = trusted_move = False
    if numbers["safetyFactor"] and numbers["safetyFactor"] < 1:
        warnings.append("The stress is above the material strength. The part would bend permanently or break, "
                        "and the real stress would differ from these numbers.")
    checks = limit("Safety factor", numbers["safetyFactor"], limits.get("safetyFactor"), True, trusted_stress) \
        + limit("Largest movement", numbers["maxMoveMm"], limits.get("maxMoveMm"), False, trusted_move, "mm")
    fields = {"Stress": [v["mises"] for v in views], "Movement": [np.linalg.norm(v["move"], axis=1) for v in views]}
    files = [write_view(output, "study-view.json", "Stress", {"Stress": "MPa", "Movement": "mm"}, views, fields,
                        [[v["move"] for v in views]])]
    return {"results": numbers, "refinementChange": change, "balance": even, "limits": checks, "warnings": warnings,
            "reliable": {"stress": trusted_stress, "move": trusted_move}, "iterations": solution["info"]["iterations"]}, files


def _modal(study, rough, limits, count, output):
    f, vectors, error, rigid = solve_modal(study, count)
    g, _, _, _ = solve_modal(rough, count)
    n = min(len(f), len(g))
    if not n:
        raise FeatureError("No vibration was found for this part.")
    change = [drift(a, b) for a, b in zip(g[:n], f[:n])]
    trusted = change[0] < 0.03 and error[0] < 1e-2
    checks = limit("Lowest frequency", float(f[0]), limits.get("minFrequencyHz"), True, trusted, "Hz")
    return _shapes(study, vectors, output, "Vibration") | {
        "results": {"frequenciesHz": f.tolist(), "freeMotions": rigid}, "refinementChange": {"frequencies": change},
        "limits": checks, "reliable": {"frequency": trusted},
        "warnings": [] if trusted else ["The frequencies still change when the grid is refined. Use a finer quality."]}, ["study-view.json"]


def _buckling(study, rough, limits, count, output):
    factors, vectors, error, solution = solve_buckling(study, count)
    before = solve_buckling(rough, count)[0]
    change = [drift(a, b) for a, b in zip(before, factors)]
    trusted = change[0] < 0.05 and error[0] < 1e-2
    checks = limit("Buckling factor", float(factors[0]), limits.get("minBucklingFactor"), True, trusted)
    return _shapes(study, vectors, output, "Buckling") | {
        "results": {"factors": factors.tolist()}, "refinementChange": {"factors": change}, "balance": balance(solution),
        "limits": checks, "reliable": {"factor": trusted},
        "warnings": [] if trusted else ["The buckling factor still changes when the grid is refined. Use a finer quality."]}, ["study-view.json"]


def _shapes(study, vectors, output, title):
    fields, moves, first = {}, [], None
    for k in range(vectors.shape[1]):
        views = study.view(vectors[:, k], stress=True)
        top = max(np.linalg.norm(v["move"], axis=1).max() for v in views)
        moves.append([v["move"] / top for v in views])
        fields[f"Shape {k + 1}"] = [np.linalg.norm(v["move"], axis=1) / top for v in views]
        first = first or views
    write_view(output, "study-view.json", title, {k: "relative" for k in fields}, first, fields, moves)
    return {}


def _thermal(study, rough, limits, _count, output):
    t, info, flows = solve_thermal(study)
    views = temperature_views(study, t)
    before = temperature_views(rough, solve_thermal(rough)[0])

    def ends(rows):
        return (min(float(v["field"][v["used"]].min()) for v in rows), max(float(v["field"][v["used"]].max()) for v in rows))
    low, high = ends(views)
    span = max(high - low, 1e-9)
    change = max(abs(a - b) for a, b in zip(ends(before), (low, high))) / span
    trusted = change < 0.05
    even = abs(sum(f["watts"] for f in flows)) / max(max(abs(f["watts"]) for f in flows), 1e-12)
    warnings = [] if trusted else ["The temperatures still change when the grid is refined. Use a finer quality."]
    if even > 1e-3:
        warnings.append("Heat in and heat out do not balance, so do not use this result.")
        trusted = False
    checks = limit("Highest temperature", high, limits.get("maxTemperature"), False, trusted, "C")
    write_view(output, "study-view.json", "Temperature", {"Temperature": "C"}, views, {"Temperature": [v["field"] for v in views]})
    return {"results": {"minTemperature": low, "maxTemperature": high, "heatFlowsW": flows},
            "refinementChange": {"temperature": change}, "balance": {"error": even}, "limits": checks,
            "warnings": warnings, "reliable": {"temperature": trusted}, "iterations": info["iterations"]}, ["study-view.json"]
