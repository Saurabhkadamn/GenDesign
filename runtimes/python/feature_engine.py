"""Rebuild a typed feature tree into solids.

Every feature is checked after it runs: the shape must be valid and the amount
of material must have changed the way that feature should change it. Unchanged
features come from a cache keyed by their resolved inputs, so an edit rebuilds
only what depends on it.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

import cadquery as cq
from cadquery.occ_impl.shapes import wiresToFaces
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Ax1, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf
from OCP.ShapeFix import ShapeFix_Shape, ShapeFix_Solid
from OCP.TopoDS import TopoDS_Shape

import formulas
import sketch_solver
from feature_catalog import FEATURES, MATERIALS, MATERIAL_FIELDS, PROFILES
from topology import Body, ReferenceError_, direction, dot, hollow, select

ENGINE = "feature-engine-1"
CLEARANCE = {"M2": 2.4, "M2.5": 2.9, "M3": 3.4, "M4": 4.5, "M5": 5.5, "M6": 6.6, "M8": 9, "M10": 11,
             "M12": 13.5, "M16": 17.5, "M20": 22, "M24": 26, "M30": 33}  # ISO 273 medium
TAPPED = {"M2": 1.6, "M2.5": 2.05, "M3": 2.5, "M4": 3.3, "M5": 4.2, "M6": 5.0, "M8": 6.8, "M10": 8.5,
          "M12": 10.2, "M16": 14, "M20": 17.5, "M24": 21, "M30": 26.5}  # coarse pitch
COUNTERBORE = {"M3": 6.5, "M4": 8, "M5": 10, "M6": 11, "M8": 15, "M10": 18, "M12": 20, "M16": 26,
               "M20": 33, "M24": 40, "M30": 50}


class FeatureError(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def volume(shape):
    return sum(s.Volume(tol=1e-7) for s in shape.Solids()) if shape is not None else 0.0


def heal(shape):
    """Give solids built inside out or left open by the kernel one correct shell."""
    solids = []
    for solid in shape.Solids():
        if solid.isValid() and solid.Volume() > 0:
            solids.append(solid)
            continue
        fixer = ShapeFix_Solid(solid.wrapped)
        fixer.Perform()
        fixed = [s for s in cq.Shape.cast(fixer.Solid()).Solids()]
        for item in fixed:
            if not item.isValid():
                deep = ShapeFix_Shape(item.wrapped)
                deep.Perform()
                item = cq.Shape.cast(deep.Shape())
            solids += item.Solids()
    if not solids:
        raise FeatureError("This does not make a closed solid.")
    return solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)


def tidy(shape):
    """Merge split coplanar faces, but only when doing so keeps the solid correct."""
    before = volume(shape)
    try:
        cleaned = shape.clean()
        if cleaned.isValid() and cleaned.Solids() and abs(volume(cleaned) - before) <= 1e-6 * max(1, before):
            return cleaned
    except Exception:
        pass
    return shape


def write_brep(shape, path):
    BRepTools.Write_s(shape.wrapped, str(path))


def read_brep(path):
    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
        raise FeatureError("A saved shape could not be read.")
    return cq.Shape.cast(shape)


class Frame:
    """Local X, Y and outward normal of a sketch or hole face."""

    def __init__(self, origin, normal):
        self.o, self.n = tuple(origin), direction(normal)
        n = self.n
        if abs(n[2]) > 0.9:
            x = (1.0, 0.0, 0.0)
            x = direction(tuple(a - dot(x, n) * b for a, b in zip(x, n)))
        else:
            x = direction((-n[1], n[0], 0.0))
        self.x = x
        self.y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])

    def at(self, u, v, w=0.0):
        return cq.Vector(*(self.o[i] + u * self.x[i] + v * self.y[i] + w * self.n[i] for i in range(3)))

    @property
    def location(self):
        return cq.Plane(origin=self.o, xDir=self.x, normal=self.n).location


BASE_PLANES = {"XY": (0, 0, 1), "XZ": (0, -1, 0), "YZ": (1, 0, 0)}


class Engine:
    def __init__(self, model, files=None, cache=None, progress=None):
        self.model, self.files = model, Path(files) if files else None
        self.cache = Path(cache) if cache else None
        self.progress = progress or (lambda text: None)
        self.values, self.bodies, self.sketches, self.tools, self.keys = {}, {}, {}, {}, {}
        self.report, self.flats, self.extra = [], {}, {}
        self.metadata = {}

    # ---- values -----------------------------------------------------------
    def number(self, value, label="value"):
        try:
            result = formulas.evaluate(value, self.values)
        except formulas.FormulaError as exc:
            raise FeatureError(f"{label}: {exc}") from None
        if isinstance(result, bool) or isinstance(result, str):
            raise FeatureError(f"{label} must be a number.")
        return float(result)

    def resolve(self, feature):
        """Turn formulas into numbers using the catalog; report the exact field."""
        kind = feature["type"]
        if kind not in FEATURES:
            raise FeatureError(f"Unknown feature type: {kind}")
        fields, given, out = FEATURES[kind][3], feature.get("inputs", {}), {}
        unknown = set(given) - set(fields)
        if unknown:
            raise FeatureError(f"{FEATURES[kind][0]} has no field named {', '.join(sorted(unknown))}.")
        for name, (ftype, label, extra) in fields.items():
            value = given.get(name, extra.get("default"))
            if value is None or value == "" and ftype != "body":
                if extra.get("required"):
                    raise FeatureError(f"{label} is missing.")
                out[name] = None
                continue
            if ftype in ("length", "angle", "number"):
                value = self.number(value, label)
            elif ftype == "count":
                raw = self.number(value, label)
                if abs(raw - round(raw)) > 1e-9 or not 0 <= raw <= 10000:
                    raise FeatureError(f"{label} must be a whole number.")
                value = int(round(raw))
            elif ftype == "bool":
                value = bool(formulas.evaluate(value, self.values)) if isinstance(value, str) else bool(value)
            elif ftype == "choice":
                if value not in extra["choices"]:
                    raise FeatureError(f"{label} must be one of: {', '.join(extra['choices'])}.")
            elif ftype in ("point2", "point3"):
                value = self.vector(value, int(ftype[-1]), label)
            elif ftype == "vector":
                value = direction(value) if isinstance(value, str) else direction(self.vector(value, 3, label))
            elif ftype in ("points2", "points3"):
                value = [self.vector(v, int(ftype[-1]), label) for v in value]
            elif ftype == "segments":
                value = [[self.number(s["length"], "Length"), self.number(s.get("bend", 0), "Bend")] for s in value]
            elif ftype == "profiles":
                value = [self.resolve_profile(p) for p in value]
            elif ftype in ("ref", "refs"):
                value = self.resolve_ref(value)
            out[name] = value
        return out

    def vector(self, value, size, label):
        if not isinstance(value, (list, tuple)) or len(value) != size:
            raise FeatureError(f"{label} needs {size} values.")
        return [self.number(v, label) for v in value]

    def resolve_ref(self, value):
        if isinstance(value, list):
            return [self.resolve_ref(v) for v in value]
        if not isinstance(value, dict):
            raise FeatureError("A face or edge selection is not in the right form.")
        return {k: self.number(v) if k in ("radius", "diameter", "expect") and v is not None
                else [self.number(c) for c in v] if k == "at" and v is not None else v for k, v in value.items()}

    def resolve_profile(self, profile):
        kind = profile.get("kind")
        if kind not in PROFILES:
            raise FeatureError(f"Unknown sketch shape: {kind}")
        unknown = set(profile) - set(PROFILES[kind]) - {"kind", "id"}
        if unknown:
            raise FeatureError(f"A {kind} has no value named {', '.join(sorted(unknown))}.")
        merged = {**PROFILES[kind], **profile}
        missing = [k for k, v in merged.items() if v is None]
        if missing:
            raise FeatureError(f"The {kind} needs {', '.join(missing)}.")

        def walk(value, key=""):
            if isinstance(value, dict):
                return {k: walk(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v, key) for v in value]
            if isinstance(value, bool) or key in ("kind", "id", "code", "file", "layer", "of", "loops", "lines",
                                                  "center", "start", "end") and isinstance(value, str):
                return value
            return self.number(value, key)

        if kind == "constrained":  # names here are point/line ids, not formulas
            names = {"lines": merged["lines"], "loops": merged["loops"]}
            solved = walk({k: v for k, v in merged.items() if k not in names})
            for source, target in ((merged["circles"], solved["circles"]), (merged["arcs"], solved["arcs"])):
                for cid, item in source.items():
                    target[cid] = {**item, "radius": self.number(item["radius"], "radius")}
            solved["constraints"] = [{**c, **({"value": self.number(c["value"], c["kind"])} if c.get("value") is not None
                                             else {})} for c in merged["constraints"]]
            return {**solved, **names}
        return walk(merged)

    # ---- bodies -----------------------------------------------------------
    def target(self, name):
        if name:
            if name not in self.bodies:
                raise FeatureError(f"There is no body named '{name}' at this point in the tree.")
            return name
        if len(self.bodies) == 1:
            return next(iter(self.bodies))
        if not self.bodies:
            raise FeatureError("There is no body yet. Add a solid first.")
        raise FeatureError("This design has several bodies. Choose which one to change.")

    def faces(self, body, refs):
        refs = refs if isinstance(refs, list) else [refs]
        item, found = self.bodies[body], []
        for ref in refs:
            for index in select(item, ref, "face"):
                if index not in found:
                    found.append(index)
        return found

    def edges(self, body, refs):
        item, found = self.bodies[body], []
        for ref in refs if isinstance(refs, list) else [refs]:
            for index in select(item, ref, "edge"):
                if index not in found:
                    found.append(index)
        return [item.edges[i][0] for i in found]

    def apply(self, feature, tool, operation, body_name, previous=()):
        """Boolean with a proof that it did something."""
        fid = feature["id"]
        tool = heal(tool)
        size = volume(tool)
        if size <= 0:
            raise FeatureError("This shape has no volume.")
        if operation == "new" or operation == "join" and not self.bodies:
            self.bodies[fid] = Body.after(tidy(tool), previous, fid)
            self.tools[fid] = [(tool, "new", fid)]
            return fid, size
        name = self.target(body_name)
        base = self.bodies[name]
        before = volume(base.shape)
        result = {"join": base.shape.fuse, "cut": base.shape.cut, "intersect": base.shape.intersect}[operation](tool)
        if not result.Solids():
            raise FeatureError("Nothing of the body is left after this feature.")
        result = tidy(result)
        change = volume(result) - before
        limit = 1e-7 * max(before, 1.0)
        if operation == "join":
            if change <= limit:
                raise FeatureError("This added no material. It is completely inside the body.")
            if change > size + max(limit, 1e-6 * size):
                raise FeatureError("The joined solid is larger than its parts, so the result is wrong.")
        elif operation == "cut":
            if change >= -limit:
                raise FeatureError("This cut removed no material. It does not touch the body.")
            if -change > size + max(limit, 1e-6 * size):
                raise FeatureError("The cut removed more than the cutting shape, so the result is wrong.")
        elif change > limit:
            raise FeatureError("The intersection is larger than the body, so the result is wrong.")
        self.replace(name, result, fid)
        self.tools[fid] = [*self.tools.get(fid, []), (tool, operation, name)]
        return name, change

    def replace(self, name, shape, feature):
        if not shape.isValid():
            shape = heal(shape)
            if not shape.isValid():
                raise FeatureError("The result is not a valid solid.")
        before = len(self.bodies[name].shape.Solids())
        self.bodies[name] = Body.after(shape, [self.bodies[name]], feature)
        after = len(shape.Solids())
        if after > before:
            self.warn(f"The body is now in {after} separate pieces.")

    def warn(self, text):
        self._warnings.append(text)

    # ---- rebuild ----------------------------------------------------------
    def rebuild(self, stop_after=None):
        features = self.model.get("features", [])
        ids = [f["id"] for f in features]
        if len(set(ids)) != len(ids):
            raise FeatureError("Two features have the same id.")
        self.values = formulas.solve_parameters(self.model.get("parameters", []))
        broken = {}
        for feature in features:
            fid, started, self._warnings = feature["id"], time.perf_counter(), []
            entry = {"id": fid, "name": feature.get("name") or fid, "type": feature["type"]}
            if feature.get("suppressed"):
                self.report.append({**entry, "status": "suppressed"})
                broken[fid] = "suppressed"
                continue
            self.progress(fid)
            bodies = dict(self.bodies)
            try:
                blocked = [d for d in self.needs(feature) if d in broken]
                if blocked:
                    raise FeatureError(f"Waiting for '{blocked[0]}', which is {broken[blocked[0]]}.")
                entry.update(self.run(feature))
                entry["status"] = "ok"
            except (FeatureError, ReferenceError_, formulas.FormulaError, sketch_solver.SketchError) as exc:
                entry.update(status="error", message=str(exc))
            except Exception as exc:
                # Kernel exceptions vary by OCCT build. Keep the class for diagnosis.
                entry.update(status="error", message=f"The shape could not be made with these values. ({type(exc).__name__})")
            if entry["status"] == "error":
                self.bodies = bodies
                broken[fid] = "failing"
            entry["seconds"] = round(time.perf_counter() - started, 4)
            if self._warnings:
                entry["warnings"] = self._warnings
            self.report.append(entry)
            if fid == stop_after:
                break
        return self

    def needs(self, feature):
        inputs, found = feature.get("inputs", {}), set()
        for name, (ftype, _, _) in FEATURES.get(feature["type"], ("", "", "", {}))[3].items():
            value = inputs.get(name)
            if ftype in ("feature", "body") and value:
                found.add(value)
            elif ftype in ("features", "bodies") and value:
                found.update(value)
        return found

    def run(self, feature):
        inputs = self.resolve(feature)
        fid, kind = feature["id"], feature["type"]
        body_field = inputs.get("body")
        touched = [self.target(body_field)] if ("body" in inputs and inputs.get("operation") != "new" and self.bodies) \
            or kind in ("fillet", "chamfer") else []
        if kind == "sketch" and inputs.get("face"):
            touched = [self._face_body(inputs["face"])]
        upstream = {n: self.keys.get(n) for n in self.needs(feature)}
        for name in inputs.get("features") or []:
            for _, _, body in self.tools.get(name, []):
                if body in self.bodies and body not in touched:
                    touched.append(body)
        file_key = None
        if kind == "import":
            file_key = hashlib.sha256(self.file(inputs["file"]).read_bytes()).hexdigest()
        for profile in inputs.get("profiles") or []:
            if profile["kind"] == "dxf":
                file_key = hashlib.sha256(self.file(profile["file"]).read_bytes()).hexdigest()
        key = digest([ENGINE, cq.__version__, kind, fid, inputs, upstream, file_key,
                      {b: self.keys.get("body:" + b) for b in touched}])
        self.keys[fid] = key
        before = {b: item for b, item in self.bodies.items()}
        hit = self.load(key, fid)
        if hit is None:
            start = sum(volume(b.shape) for b in self.bodies.values())
            extra = getattr(self, "do_" + kind)(feature, inputs) or {}
            changed = [b for b in self.bodies if before.get(b) is not self.bodies[b]]
            facts = {"volumeChange": sum(volume(b.shape) for b in self.bodies.values()) - start, **extra}
            hit = {"facts": facts, "bodies": changed, "removed": [b for b in before if b not in self.bodies],
                   "warnings": self._warnings}
            self.store(key, fid, hit)
            hit["cached"] = False
        for name in hit["bodies"]:
            self.keys["body:" + name] = digest([key, name])
        return {**hit["facts"], "cached": hit["cached"], "bodies": hit["bodies"]}

    def store(self, key, fid, hit):
        if not self.cache:
            return
        folder = self.cache / key[:2] / key
        if folder.exists():
            return
        draft = folder.with_name(folder.name + ".tmp")
        draft.mkdir(parents=True, exist_ok=True)
        record = {**hit, "owners": {}, "tools": [], "flat": self.flats.get(fid), "metadata": self.metadata.get(fid)}
        for i, name in enumerate(hit["bodies"]):
            write_brep(self.bodies[name].shape, draft / f"body{i}.brep")
            record["owners"][name] = self.bodies[name].owners
        for i, (tool, operation, name) in enumerate(self.tools.get(fid, [])):
            write_brep(tool, draft / f"tool{i}.brep")
            record["tools"].append([operation, name])
        if fid in self.sketches:
            face, frame = self.sketches[fid]
            write_brep(face, draft / "sketch.brep")
            record["frame"] = [frame.o, frame.n]
        (draft / "record.json").write_text(json.dumps(record), encoding="utf-8")
        try:
            draft.rename(folder)
        except OSError:
            pass  # another worker stored the same result first

    def load(self, key, fid):
        folder = self.cache / key[:2] / key if self.cache else None
        if not folder or not (folder / "record.json").exists():
            return None
        try:
            record = json.loads((folder / "record.json").read_text(encoding="utf-8"))
            loaded = {}
            for i, name in enumerate(record["bodies"]):
                shape, owners = read_brep(folder / f"body{i}.brep"), record["owners"][name]
                body = Body(shape, owners)
                if len(owners) != len(body.faces) or not shape.isValid():
                    return None
                loaded[name] = body
            tools = [(read_brep(folder / f"tool{i}.brep"), op, name) for i, (op, name) in enumerate(record["tools"])]
            if record.get("frame"):
                self.sketches[fid] = (read_brep(folder / "sketch.brep"), Frame(*record["frame"]))
        except (OSError, ValueError, KeyError):
            return None  # a damaged cache entry is only a slower rebuild
        for name in record["removed"]:
            self.bodies.pop(name, None)
        self.bodies.update(loaded)
        if tools:
            self.tools[fid] = tools
        if record.get("flat"):
            self.flats[fid] = record["flat"]
        if record.get("metadata"):
            self.metadata[fid] = record["metadata"]
        self._warnings.extend(record["warnings"])
        return {**record, "cached": True}

    def file(self, name):
        if not self.files or not isinstance(name, str) or Path(name).name != name:
            raise FeatureError("The imported file is not available.")
        path = self.files / name
        if not path.is_file():
            raise FeatureError(f"The imported file '{name}' is missing.")
        return path

    # ---- sketches ---------------------------------------------------------
    def _face_body(self, ref):
        hits = []
        for name, body in self.bodies.items():
            try:
                select(body, ref, "face")
                hits.append(name)
            except ReferenceError_:
                pass
        if len(hits) != 1:
            raise ReferenceError_(f"The chosen face was found on {len(hits)} bodies. Please choose again.")
        return hits[0]

    def face_frame(self, body, ref, origin):
        found = self.faces(body, ref)
        if len(found) != 1:
            raise FeatureError(f"Choose exactly one face; this selects {len(found)}.")
        info = self.bodies[body].infos[found[0]]
        if info["kind"] != "plane":
            raise FeatureError("Choose a flat face.")
        normal, base = info["normal"], info["center"]
        if origin == "world":
            base = tuple(dot(info["center"], normal) * n for n in normal)
        else:
            b = info["box"]
            middle = tuple((b[i] + b[i + 3]) / 2 for i in range(3))
            base = tuple(m - (dot(middle, normal) - dot(info["center"], normal)) * n for m, n in zip(middle, normal))
        return Frame(base, normal), found[0]

    def do_sketch(self, feature, p):
        if p["face"]:
            frame, _ = self.face_frame(self._face_body(p["face"]), p["face"], p["origin"])
        else:
            frame = Frame((0, 0, 0), BASE_PLANES[p["plane"]])
        if p["offset"]:
            frame = Frame(frame.at(0, 0, p["offset"]).toTuple(), frame.n)
        wires, freedom = [], 0
        for profile in p["profiles"]:
            made, free = self.wires(profile)
            wires += made
            freedom += free
        if not wires:
            raise FeatureError("Draw at least one closed shape.")
        for wire in wires:
            if not wire.IsClosed():
                raise FeatureError("A sketch shape is not closed.")
        faces = wiresToFaces(wires)
        if any(not f.isValid() or f.Area() < 1e-9 for f in faces):
            raise FeatureError("The sketch shapes cross each other or have no area.")
        flat = cq.Compound.makeCompound(faces)
        self.sketches[feature["id"]] = (flat.moved(frame.location), frame)
        if freedom:
            self.warn(f"The sketch can still move in {freedom} ways. Add dimensions to fix it fully.")
        return {"areaMm2": sum(f.Area() for f in faces), "freedom": freedom}

    def wires(self, p):
        kind, V = p["kind"], lambda x, y: cq.Vector(x, y, 0)
        Edge, Wire = cq.Edge, cq.Wire

        def placed(wire):
            return [wire.moved(cq.Location(cq.Vector(p["x"], p["y"], 0), cq.Vector(0, 0, 1), p.get("angle", 0)))]

        def positive(*names):
            for name in names:
                if p[name] <= 0:
                    raise FeatureError(f"The {kind} {name} must be more than zero.")

        if kind == "rectangle":
            positive("width", "height")
            w, h = p["width"] / 2, p["height"] / 2
            wire = Wire.makePolygon([V(-w, -h), V(w, -h), V(w, h), V(-w, h)], close=True)
            if p["corner"]:
                if p["corner"] >= min(w, h):
                    raise FeatureError("The rectangle corner radius is too large.")
                wire = wire.fillet2D(p["corner"], wire.Vertices())
            return placed(wire), 0
        if kind == "circle":
            positive("diameter")
            return placed(Wire.makeCircle(p["diameter"] / 2, V(0, 0), cq.Vector(0, 0, 1))), 0
        if kind == "ellipse":
            positive("width", "height")
            a, b = p["width"] / 2, p["height"] / 2
            turned = b > a
            wire = Wire.makeEllipse(max(a, b), min(a, b), V(0, 0), cq.Vector(0, 0, 1), cq.Vector(0 if turned else 1, 1 if turned else 0, 0))
            return placed(wire), 0
        if kind == "slot":
            positive("length", "width")
            if p["length"] <= p["width"]:
                raise FeatureError("The slot length must be more than its width.")
            r, s = p["width"] / 2, (p["length"] - p["width"]) / 2
            return placed(Wire.assembleEdges([
                Edge.makeLine(V(-s, -r), V(s, -r)), Edge.makeThreePointArc(V(s, -r), V(s + r, 0), V(s, r)),
                Edge.makeLine(V(s, r), V(-s, r)), Edge.makeThreePointArc(V(-s, r), V(-s - r, 0), V(-s, -r))])), 0
        if kind == "polygon":
            positive("diameter")
            n = int(round(p["sides"]))
            if not 3 <= n <= 200:
                raise FeatureError("A polygon needs 3 to 200 sides.")
            r = p["diameter"] / 2
            return placed(Wire.makePolygon([V(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n))
                                            for i in range(n)], close=True)), 0
        if kind == "polyline":
            points = [V(*q) for q in p["points"]]
            if len(points) > 2 and (points[0] - points[-1]).Length < 1e-7:
                points.pop()
            if len(points) < 3:
                raise FeatureError("A polyline needs at least 3 points.")
            return [Wire.makePolygon(points, close=True)], 0
        if kind == "path":
            at, edges = V(*p["start"]), []
            first = at
            for item in p["segments"]:
                to = V(*item["to"])
                if item.get("through"):
                    edges.append(Edge.makeThreePointArc(at, V(*item["through"]), to))
                elif item.get("spline"):
                    edges.append(Edge.makeSpline([at, *(V(*q) for q in item["spline"]), to]))
                else:
                    edges.append(Edge.makeLine(at, to))
                at = to
            if (at - first).Length > 1e-7:
                edges.append(Edge.makeLine(at, first))
            return [Wire.assembleEdges(edges)], 0
        if kind == "airfoil":
            return placed(airfoil(str(p["code"]), p["chord"])), 0
        if kind == "dxf":
            from interop import dxf_wires
            return dxf_wires(self.file(p["file"]), p["layer"], p["scale"]), 0
        return self.constrained(p)

    def constrained(self, p):
        circles = {**{k: dict(v) for k, v in p["circles"].items()}, **{k: dict(v) for k, v in p["arcs"].items()}}
        solved = sketch_solver.solve(p["points"], p["lines"], circles, p["constraints"])
        at = {k: cq.Vector(*v, 0) for k, v in solved["points"].items()}
        wires = []
        for loop in p["loops"]:
            edges = []
            for name in loop:
                if name in p["lines"]:
                    a, b = p["lines"][name]
                    edges.append(cq.Edge.makeLine(at[a], at[b]))
                elif name in circles:
                    item, r = circles[name], solved["radii"][name]
                    c = at[item["center"]]
                    if item.get("start"):
                        a, b = at[item["start"]], at[item["end"]]
                        t0 = math.atan2(a.y - c.y, a.x - c.x)
                        t1 = math.atan2(b.y - c.y, b.x - c.x)
                        while t1 <= t0:
                            t1 += 2 * math.pi  # arcs run anticlockwise from start to end
                        m = (t0 + t1) / 2
                        edges.append(cq.Edge.makeThreePointArc(a, cq.Vector(c.x + r * math.cos(m), c.y + r * math.sin(m), 0), b))
                    else:
                        edges.append(cq.Edge.makeCircle(r, c, cq.Vector(0, 0, 1)))
                else:
                    raise FeatureError(f"The sketch loop uses '{name}', which does not exist.")
            wires.append(cq.Wire.assembleEdges(edges))
        return wires, solved["freedom"]

    def sketch(self, name):
        if name not in self.sketches:
            raise FeatureError(f"'{name}' is not a finished sketch.")
        return self.sketches[name]

    def reach(self, frame):
        boxes = [b.shape.BoundingBox() for b in self.bodies.values()]
        corners = [abs(v) for b in boxes for v in (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)]
        return 2 * (sum(abs(v) for v in frame.o) + 2 * max(corners, default=100)) + 10

    # ---- solids -----------------------------------------------------------
    def do_extrude(self, feature, p):
        flat, frame = self.sketch(p["sketch"])
        n = cq.Vector(*frame.n) * (-1 if p["reverse"] else 1)
        start = cq.Vector(0, 0, 0)
        length = p["distance"]
        if p["through_all"]:
            if p["operation"] not in ("cut", "intersect"):
                raise FeatureError("'Through everything' is only for cuts.")
            length = 2 * self.reach(frame)
            start = n * (-length / 2)
        elif length <= 0:
            raise FeatureError("Distance must be more than zero. Use 'Reverse direction' for the other side.")
        elif p["symmetric"]:
            start = n * (-length / 2)
        elif p["distance2"]:
            start, length = n * (-p["distance2"]), length + p["distance2"]
        solids = [cq.Solid.extrudeLinear(face.moved(cq.Location(start)), n * length, p["taper"]) for face in flat.Faces()]
        tool = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
        self.apply(feature, tool, p["operation"], p["body"])

    def do_revolve(self, feature, p):
        flat, frame = self.sketch(p["sketch"])
        if not 0 < abs(p["angle"]) <= 360:
            raise FeatureError("The angle must be between 0 and 360 degrees.")
        a, b = frame.at(*p["axis_start"]), frame.at(*p["axis_end"])
        solids = [cq.Solid.revolve(face, p["angle"], a, b) for face in flat.Faces()]
        self.apply(feature, solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids), p["operation"], p["body"])

    def do_sweep(self, feature, p):
        flat, _ = self.sketch(p["sketch"])
        points = [cq.Vector(*q) for q in p["path"]]
        if len(points) < 2:
            raise FeatureError("The path needs at least two points.")
        if p["smooth"]:
            path = cq.Wire.assembleEdges([cq.Edge.makeSpline(points)])
        elif p["bend_radius"] and len(points) > 2:
            path = cq.Wire.assembleEdges(rounded_path(points, p["bend_radius"]))
        else:
            path = cq.Wire.makePolygon(points)
        solids = [cq.Solid.sweep(face.outerWire(), face.innerWires(), path, transitionMode="right") for face in flat.Faces()]
        self.apply(feature, solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids), p["operation"], p["body"])

    def do_loft(self, feature, p):
        wires = []
        for name in p["sketches"]:
            faces = self.sketch(name)[0].Faces()
            if len(faces) != 1 or faces[0].innerWires():
                raise FeatureError("Each loft sketch needs exactly one shape without holes.")
            wires.append(faces[0].outerWire())
        if len(wires) < 2:
            raise FeatureError("A loft needs at least two sketches.")
        self.apply(feature, cq.Solid.makeLoft(wires, p["ruled"]), p["operation"], p["body"])

    def do_box(self, feature, p):
        for name in ("length", "width", "height"):
            if p[name] <= 0:
                raise FeatureError(f"{name.capitalize()} must be more than zero.")
        x, y, z = p["position"]
        if p["centered"]:
            x, y = x - p["length"] / 2, y - p["width"] / 2
        self.apply(feature, cq.Solid.makeBox(p["length"], p["width"], p["height"], cq.Vector(x, y, z)), p["operation"], p["body"])

    def do_cylinder(self, feature, p):
        at, n = cq.Vector(*p["position"]), cq.Vector(*p["direction"])
        if p["diameter"] <= 0 or p["height"] <= 0:
            raise FeatureError("Diameter and height must be more than zero.")
        top = p["top_diameter"]
        tool = (cq.Solid.makeCylinder(p["diameter"] / 2, p["height"], at, n) if top is None or top == p["diameter"]
                else cq.Solid.makeCone(p["diameter"] / 2, top / 2, p["height"], at, n))
        if p["inner_diameter"]:
            if p["inner_diameter"] >= p["diameter"]:
                raise FeatureError("The inner diameter must be smaller than the outside.")
            tool = tool.cut(cq.Solid.makeCylinder(p["inner_diameter"] / 2, p["height"], at, n))
        self.apply(feature, tool, p["operation"], p["body"])

    def do_sphere(self, feature, p):
        if p["diameter"] <= 0:
            raise FeatureError("Diameter must be more than zero.")
        self.apply(feature, cq.Solid.makeSphere(p["diameter"] / 2, cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), -90, 90, 360)
                   .moved(cq.Location(cq.Vector(*p["position"]))), p["operation"], p["body"])

    def do_torus(self, feature, p):
        if not 0 < p["section"] < p["diameter"]:
            raise FeatureError("The section must be more than zero and smaller than the ring.")
        self.apply(feature, cq.Solid.makeTorus(p["diameter"] / 2, p["section"] / 2, cq.Vector(*p["position"]),
                                               cq.Vector(*p["direction"])), p["operation"], p["body"])

    def do_gear(self, feature, p):
        tool, facts = gear(p)
        self.apply(feature, tool.moved(cq.Location(cq.Vector(*p["position"]), cq.Vector(0, 0, 1), p["rotation"])),
                   p["operation"], p["body"])
        self.metadata[feature["id"]] = facts
        return facts

    def do_bent_sheet(self, feature, p):
        tool, flat = bent_sheet(p)
        x, y, z = p["position"]
        self.apply(feature, tool.moved(cq.Location(cq.Vector(x, y, z))), p["operation"], p["body"])
        self.flats[feature["id"]] = flat
        return {"flatLengthMm": flat["length"], "flatWidthMm": flat["width"]}

    # ---- machining --------------------------------------------------------
    def do_hole(self, feature, p):
        name = self.target(p["body"])
        frame, _ = self.face_frame(name, p["face"], p["origin"])
        d = p["diameter"]
        if p["size"] != "custom":
            d = d or (CLEARANCE if p["fit"] == "clearance" else TAPPED)[p["size"]]
        if not d or d <= 0:
            raise FeatureError("Give a hole diameter or a standard size.")
        through = p["depth"] is None
        depth = self.reach(frame) if through else p["depth"]
        if depth <= 0:
            raise FeatureError("Depth must be more than zero.")
        tools = []
        down = cq.Vector(*frame.n) * -1
        nominal = float(p["size"][1:]) if p["size"] != "custom" else None
        for u, v in p["positions"]:
            top = frame.at(u, v)
            tool = cq.Solid.makeCylinder(d / 2, depth, top, down)
            if p["drill_point"] and not through:
                tool = tool.fuse(cq.Solid.makeCone(d / 2, 0, d / 2 / math.tan(math.radians(59)), top + down * depth, down))
            if p["style"] == "counterbore":
                hd = p["head_diameter"] or COUNTERBORE.get(p["size"])
                hh = p["head_depth"] or (nominal * 1.1 if nominal else None)
                if not hd or not hh or hd <= d:
                    raise FeatureError("Give a counterbore diameter larger than the hole, and its depth.")
                tool = tool.fuse(cq.Solid.makeCylinder(hd / 2, hh, top, down))
            elif p["style"] == "countersink":
                hd = p["head_diameter"] or (nominal * 2.24 if nominal else None)
                if not hd or hd <= d:
                    raise FeatureError("Give a countersink diameter larger than the hole.")
                tool = tool.fuse(cq.Solid.makeCone(hd / 2, 0, hd / 2, top, down))
            tools.append(tool)
        before = volume(self.bodies[name].shape)
        base = self.bodies[name].shape
        for index, tool in enumerate(tools):
            wall = base.intersect(cq.Solid.makeCylinder(d / 2, min(depth, d / 2), frame.at(*p["positions"][index]), down))
            share = volume(wall) / (math.pi * d * d / 4 * min(depth, d / 2))
            if share < 1e-6:
                raise FeatureError(f"Hole {index + 1} misses the part.")
            if share < 0.98 and p["style"] == "plain":
                self.warn(f"Hole {index + 1} runs over an edge or another opening.")
        self.apply(feature, tools[0] if len(tools) == 1 else cq.Compound.makeCompound(tools), "cut", name)
        facts = {"holes": len(tools), "diameterMm": d, "through": through, "depthMm": None if through else depth,
                 "thread": p["size"] if p["size"] != "custom" and p["fit"] == "tapped" else None,
                 "removedMm3": before - volume(self.bodies[name].shape)}
        self.metadata[feature["id"]] = facts
        return facts

    def edge_treatment(self, feature, p, action, word):
        name = self.target(p["body"])
        body = self.bodies[name]
        if len(body.shape.Solids()) > 1:
            raise FeatureError(f"This body is in several pieces, so {word} edges is not reliable.")
        edges = self.edges(name, p["edges"])
        try:
            result = action(body.shape.Solids()[0], edges)
        except Exception:
            raise FeatureError(f"These edges cannot take this size. Try a smaller {word}.") from None
        if not result.isValid():
            raise FeatureError(f"This {word} is too large here and gives a broken shape. Use a smaller size.")
        before, after = volume(body.shape), volume(result)
        box, grown = body.shape.BoundingBox(), result.BoundingBox()
        if abs(after - before) < 1e-9 * before or len(result.Faces()) == len(body.faces) and after == before:
            raise FeatureError(f"The {word} changed nothing.")
        if grown.DiagonalLength > box.DiagonalLength * (1 + 1e-6) or after <= 0:
            raise FeatureError(f"The {word} made the part larger, so the result is wrong.")
        self.replace(name, result, feature["id"])
        return {"edges": len(edges)}

    def do_fillet(self, feature, p):
        if p["radius"] <= 0:
            raise FeatureError("Radius must be more than zero.")
        return self.edge_treatment(feature, p, lambda s, e: s.fillet(p["radius"], e), "radius")

    def do_chamfer(self, feature, p):
        if p["distance"] <= 0:
            raise FeatureError("Distance must be more than zero.")
        return self.edge_treatment(feature, p, lambda s, e: s.chamfer(p["distance"], p["distance2"], e), "chamfer")

    def do_shell(self, feature, p):
        name = self.target(p["body"])
        body = self.bodies[name]
        t = p["thickness"]
        if t <= 0:
            raise FeatureError("Wall thickness must be more than zero.")
        opened = [body.faces[i] for i in self.faces(name, p["open_faces"])] if p["open_faces"] else []
        solid = body.shape.Solids()[0]
        try:
            if opened:
                result = solid.hollow(opened, -t, 1e-4, "intersection")
            else:
                inner = solid.hollow([], -t, 1e-4, "intersection")
                result = inner if volume(inner) < volume(solid) * (1 - 1e-9) else solid.cut(inner)
            result = heal(result)
        except Exception:
            raise FeatureError("This wall thickness does not fit the shape. Try a thinner wall.") from None
        before, after = volume(body.shape), volume(result)
        area = sum(f.Area() for f in body.faces)
        # A wall can never contain more than skin area times thickness (convex case is less).
        if not 0 < after < before * (1 - 1e-6):
            raise FeatureError("The shell removed no material, so the inside was not made.")
        if after > area * t * 1.5:
            raise FeatureError("The wall is much thicker than asked, so the result is wrong.")
        self.replace(name, result, feature["id"])

    def do_draft(self, feature, p):
        name = self.target(p["body"])
        body = self.bodies[name]
        frame, _ = self.face_frame(name, p["neutral_face"], "center")
        from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
        maker = BRepOffsetAPI_DraftAngle(body.shape.wrapped)
        for index in self.faces(name, p["faces"]):
            maker.Add(body.faces[index].wrapped, gp_Dir(*frame.n), math.radians(p["angle"]),
                      gp_Pln(gp_Pnt(*frame.o), gp_Dir(*frame.n)))
            if not maker.AddDone():
                raise FeatureError("One of these faces cannot take a draft from this fixed face.")
        maker.Build()
        if not maker.IsDone():
            raise FeatureError("This draft angle does not fit the shape.")
        result = heal(cq.Shape.cast(maker.Shape()))
        if abs(volume(result) - volume(body.shape)) < 1e-9 * volume(body.shape):
            raise FeatureError("The draft changed nothing.")
        self.replace(name, result, feature["id"])

    # ---- direct edits -----------------------------------------------------
    def do_push_pull(self, feature, p):
        name = self.target(p["body"])
        frame, index = self.face_frame(name, p["face"], "center")
        if abs(p["distance"]) < 1e-9:
            raise FeatureError("Distance cannot be zero.")
        face = self.bodies[name].faces[index]
        tool = cq.Solid.extrudeLinear(face, cq.Vector(*frame.n) * p["distance"])
        self.apply(feature, heal(tool), "join" if p["distance"] > 0 else "cut", name)

    def defeature(self, shape, faces):
        maker = BRepAlgoAPI_Defeaturing()
        maker.SetShape(shape.wrapped)
        for face in faces:
            maker.AddFaceToRemove(face.wrapped)
        maker.Build()
        if not maker.IsDone():
            raise FeatureError("These faces cannot be removed cleanly. Choose the whole hole, round or pocket.")
        result = heal(cq.Shape.cast(maker.Shape()))
        if len(result.Faces()) >= len(shape.Faces()):
            raise FeatureError("These faces could not be removed. Choose the whole hole, round or pocket.")
        return result

    def do_remove_faces(self, feature, p):
        name = self.target(p["body"])
        body = self.bodies[name]
        picked = self.faces(name, p["faces"])
        self.replace(name, tidy(self.defeature(body.shape, [body.faces[i] for i in picked])), feature["id"])
        return {"facesRemoved": len(picked)}

    def do_resize_hole(self, feature, p):
        name = self.target(p["body"])
        body, d = self.bodies[name], p["diameter"]
        if d <= 0:
            raise FeatureError("Diameter must be more than zero.")
        groups = {}
        for index in self.faces(name, p["faces"]):
            info = body.infos[index]
            if info["kind"] != "cylinder" or not hollow(body.faces[index], info):
                raise FeatureError("Choose only round hole walls.")
            groups.setdefault(info["signature"], []).append(index)
        shape = body.shape
        for faces in groups.values():
            info = body.infos[faces[0]]
            axis = info["axis"]
            along = []
            for index in faces:
                for vertex in body.faces[index].Vertices():
                    along.append(dot(vertex.toTuple(), axis))
            low, high = min(along), max(along)
            start = cq.Vector(*(o + low * a for o, a in zip(info["origin"], axis)))
            if abs(d / 2 - info["radius"]) < 1e-9:
                raise FeatureError("The hole already has this diameter.")
            if d / 2 < info["radius"]:
                ring = cq.Solid.makeCylinder(info["radius"], high - low, start, cq.Vector(*axis)).cut(
                    cq.Solid.makeCylinder(d / 2, high - low, start, cq.Vector(*axis)))
                shape = shape.fuse(ring)
            else:
                shape = shape.cut(cq.Solid.makeCylinder(d / 2, high - low, start, cq.Vector(*axis)))
        self.replace(name, tidy(heal(shape)), feature["id"])
        return {"holes": len(groups), "diameterMm": d}

    # ---- patterns ---------------------------------------------------------
    def missed(self, copies, body):
        """How many copies are away from the body. The exact distance is measured only for short patterns."""
        shape = self.bodies[body].shape
        box, count = shape.BoundingBox(), 0
        for copy in copies:
            b = copy.BoundingBox()
            apart = (b.xmin >= box.xmax or b.xmax <= box.xmin or b.ymin >= box.ymax or b.ymax <= box.ymin
                     or b.zmin >= box.zmax or b.zmax <= box.zmin)
            count += apart or (len(copies) <= 40 and shape.distance(copy) > 1e-6)
        return count

    def repeat(self, feature, names, moves):
        if not moves:
            raise FeatureError("The pattern makes no copies. Use a count of 2 or more.")
        if len(moves) * len(names) > 2000:
            raise FeatureError("This pattern makes more than 2000 copies.")
        total = 0
        for name in names:
            if name not in self.tools:
                raise FeatureError(f"'{name}' cannot be repeated. Repeat solids, cuts or holes, then round the edges.")
            for tool, operation, body in list(self.tools[name]):
                copies = [cq.Shape.cast(move(tool)) for move in moves]
                if operation == "new":
                    for i, copy in enumerate(copies):
                        key = f"{feature['id']}_{len(self.bodies)}" if len(copies) * len(names) > 1 else feature["id"]
                        self.bodies[key] = Body.after(copy, (), feature["id"])
                    total += len(copies)
                    continue
                before = volume(self.bodies[body].shape)
                away = self.missed(copies, body) if operation == "cut" else 0
                self.apply(feature, copies[0] if len(copies) == 1 else cq.Compound.makeCompound(copies), operation, body)
                each = volume(tool)
                change = abs(volume(self.bodies[body].shape) - before)
                if away:
                    self.warn(f"{away} of the {len(copies)} copies {'does' if away == 1 else 'do'} not touch the body and cut nothing. "
                              "Check the spacing and its direction (a negative spacing goes the other way).")
                elif operation == "cut" and change < 0.02 * min(each, before) and change < each * len(copies) * 1e-4:
                    self.warn("Most copies do not touch the body.")
                total += len(copies)
        return {"copies": total}

    def do_linear_pattern(self, feature, p):
        moves = []
        for j in range(max(1, p["count2"])):
            for i in range(max(1, p["count"])):
                if i or j:
                    shift = [i * p["spacing"] * a + j * p["spacing2"] * b for a, b in zip(p["direction"], p["direction2"])]
                    moves.append(lambda s, v=shift: s.moved(cq.Location(cq.Vector(*v))).wrapped)
        if p["count"] > 1 and not p["spacing"] or p["count2"] > 1 and not p["spacing2"]:
            raise FeatureError("Spacing cannot be zero.")
        return self.repeat(feature, p["features"], moves)

    def do_circular_pattern(self, feature, p):
        full = abs(abs(p["angle"]) - 360) < 1e-9
        step = p["angle"] / (p["count"] if full else max(1, p["count"] - 1))
        axis = gp_Ax1(gp_Pnt(*p["center"]), gp_Dir(*p["axis"]))

        def turn(shape, angle):
            t = gp_Trsf()
            t.SetRotation(axis, math.radians(angle))
            return shape.moved(cq.Location(t)).wrapped

        return self.repeat(feature, p["features"], [lambda s, a=i * step: turn(s, a) for i in range(1, p["count"])])

    def do_mirror(self, feature, p):
        n = BASE_PLANES[p["plane"]]
        base = cq.Vector(*(abs(c) * p["offset"] for c in n))
        return self.repeat(feature, p["features"], [lambda s: s.mirror(cq.Vector(*n), base).wrapped])

    # ---- bodies -----------------------------------------------------------
    def do_combine(self, feature, p):
        name, tools = self.target(p["body"]), p["tools"]
        if name in tools or any(t not in self.bodies for t in tools):
            raise FeatureError("Choose other existing bodies as tools.")
        owners = [self.bodies[t] for t in tools]
        for tool in tools:
            self.apply(feature, self.bodies[tool].shape, p["operation"], name)
        self.tools.pop(feature["id"], None)
        self.bodies[name] = Body.after(self.bodies[name].shape, [Body(self.bodies[name].shape, [
            o if o != feature["id"] else None for o in self.bodies[name].owners]), *owners], feature["id"])
        if not p["keep_tools"]:
            for tool in tools:
                self.bodies.pop(tool)

    def do_move_body(self, feature, p):
        name = self.target(p["body"])
        body = self.bodies[name]
        moved = body.shape.moved(cq.Location(*p["position"], *p["rotation"]))
        self.bodies[feature["id"] if p["copy"] else name] = Body(moved, list(body.owners))

    def do_import(self, feature, p):
        from interop import load_shape
        shape, facts = load_shape(self.file(p["file"]))
        if p["scale"] != 1:
            if p["scale"] <= 0:
                raise FeatureError("Scale must be more than zero.")
            shape = shape.scale(p["scale"])
        solids = shape.Solids()
        if not solids:
            raise FeatureError("This file has surfaces but no closed solid. " + facts.get("advice", ""))
        if p["body_index"] is not None:
            if not 1 <= p["body_index"] <= len(solids):
                raise FeatureError(f"This file has {len(solids)} solids; choose 1 to {len(solids)}.")
            solids = [solids[p["body_index"] - 1]]
        self.apply(feature, solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids), p["operation"], p["body"])
        return {**facts, "solids": len(solids)}

    def do_code(self, feature, p):
        scope = {"cq": cq, "math": math, "__name__": "forma_custom_shape"}
        try:
            exec(compile(p["source"], f"feature:{feature['id']}", "exec"), scope)  # noqa: S102 - isolated worker only
            build = scope["build"]
            base = self.bodies[self.target(p["body"])].shape if self.bodies and p["operation"] != "new" else None
            made = build(dict(self.values), base)
        except KeyError:
            raise FeatureError("The code must define build(p, body).") from None
        except Exception as exc:
            line = next((t.tb_lineno for t in _frames(exc) if t.tb_frame.f_code.co_filename.startswith("feature:")), None)
            raise FeatureError(f"The custom code failed{f' on line {line}' if line else ''}: {type(exc).__name__}: {str(exc)[:200]}") from None
        if isinstance(made, cq.Workplane):
            made = cq.Compound.makeCompound([v for v in made.vals() if isinstance(v, cq.Shape)])
        if not isinstance(made, cq.Shape):
            raise FeatureError("build() must return a CadQuery shape.")
        self.apply(feature, made, p["operation"], p["body"])


def _frames(exc):
    trace = exc.__traceback__
    while trace:
        yield trace
        trace = trace.tb_next


def rounded_path(points, radius):
    edges, at = [], points[0]
    for before, corner, after in zip(points, points[1:], points[2:]):
        a, b = (before - corner).normalized(), (after - corner).normalized()
        half = a.getAngle(b) / 2
        if half > math.pi / 2 - 1e-6:
            continue
        cut = radius / math.tan(half)
        if cut >= min((before - corner).Length, (after - corner).Length):
            raise FeatureError("The path corner radius is too large for its straight parts.")
        s, e = corner + a * cut, corner + b * cut
        bisector = (a + b).normalized()
        middle = corner + bisector * (radius / math.sin(half) - radius)
        edges += [cq.Edge.makeLine(at, s), cq.Edge.makeThreePointArc(s, middle, e)]
        at = e
    edges.append(cq.Edge.makeLine(at, points[-1]))
    return edges


def airfoil(code, chord):
    """NACA 4-digit section with a closed trailing edge."""
    code = code.split(".")[0].zfill(4)
    if not code.isdigit() or len(code) != 4 or chord <= 0:
        raise FeatureError("Use a NACA 4-digit code such as 2412, and a chord above zero.")
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    if not t:
        raise FeatureError("The airfoil thickness cannot be zero.")
    upper, lower = [], []
    for i in range(41):
        x = (1 - math.cos(math.pi * i / 40)) / 2
        y = 5 * t * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
        if p and x < p:
            c, slope = m / p**2 * (2 * p * x - x * x), 2 * m / p**2 * (p - x)
        elif p:
            c, slope = m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x * x), 2 * m / (1 - p) ** 2 * (p - x)
        else:
            c = slope = 0
        a = math.atan(slope)
        upper.append(cq.Vector((x - y * math.sin(a)) * chord, (c + y * math.cos(a)) * chord, 0))
        lower.append(cq.Vector((x + y * math.sin(a)) * chord, (c - y * math.cos(a)) * chord, 0))
    tail = cq.Vector(chord, 0, 0)
    upper[-1] = lower[-1] = tail
    return cq.Wire.assembleEdges([cq.Edge.makeSpline(upper[::-1] + lower[1:-1] + [tail])])


def gear(p):
    m, z, alpha = p["module"], p["teeth"], math.radians(p["pressure_angle"])
    if m <= 0 or z < 5 or p["width"] <= 0 or not 10 <= p["pressure_angle"] <= 30 or abs(p["helix_angle"]) > 45:
        raise FeatureError("Check the gear values: module and width above zero, 5 or more teeth, "
                           "pressure angle 10 to 30, helix angle up to 45.")
    beta = math.radians(p["helix_angle"])
    mt = m / math.cos(beta)
    at = math.atan(math.tan(alpha) / math.cos(beta))
    r = mt * z / 2
    rb = r * math.cos(at)
    ra, rf = r + m * (1 + p["profile_shift"]), r - m * (1.25 - p["profile_shift"])
    if p["bore"] >= 2 * rf:
        raise FeatureError("The bore is larger than the gear root.")

    def inv(a):
        return math.tan(a) - a

    half = math.pi / (2 * z) + (2 * p["profile_shift"] * math.tan(alpha) * m - p["backlash"]) / (2 * r) + inv(at)

    def flank(radius):
        return half - inv(math.acos(min(1, rb / radius)))

    if flank(ra) <= 0:
        raise FeatureError("The teeth come to a point. Reduce the profile shift.")
    start = max(rb, rf)
    radii = [start + (ra - start) * (i / 11) ** 1.5 for i in range(12)]

    def at_(radius, angle):
        return cq.Vector(radius * math.cos(angle), radius * math.sin(angle), 0)

    edges, pitch = [], 2 * math.pi / z
    for tooth in range(z):
        c = tooth * pitch
        right = [at_(q, c - flank(q)) for q in radii]
        left = [at_(q, c + flank(q)) for q in reversed(radii)]
        low = flank(start)
        if rf < rb:
            edges.append(cq.Edge.makeLine(at_(rf, c - low), right[0]))
        edges.append(cq.Edge.makeSpline(right))
        edges.append(cq.Edge.makeThreePointArc(right[-1], at_(ra, c), left[0]))
        edges.append(cq.Edge.makeSpline(left))
        if rf < rb:
            edges.append(cq.Edge.makeLine(left[-1], at_(rf, c + low)))
        a0, a1 = c + low, c + pitch - low
        edges.append(cq.Edge.makeThreePointArc(at_(rf if rf < rb else start, a0), at_(rf, (a0 + a1) / 2) if rf < rb
                     else at_(rf, (a0 + a1) / 2), at_(rf if rf < rb else start, a1)))
    outer = cq.Wire.assembleEdges(edges)
    inner = [cq.Wire.makeCircle(p["bore"] / 2, cq.Vector(0, 0, 0), cq.Vector(0, 0, 1))] if p["bore"] else []
    up = cq.Vector(0, 0, p["width"])
    if beta:
        twist = math.degrees(p["width"] * math.tan(beta) / r)
        solid = cq.Solid.extrudeLinearWithRotation(outer, inner, cq.Vector(0, 0, 0), up, twist)
    else:
        solid = cq.Solid.extrudeLinear(outer, inner, up)
    contact = z >= 2 / math.sin(at) ** 2 * (1 - p["profile_shift"]) - 1e-9
    return solid, {"pitchDiameterMm": 2 * r, "outsideDiameterMm": 2 * ra, "rootDiameterMm": 2 * rf,
                   "baseDiameterMm": 2 * rb, "undercutRisk": not contact}


def bent_sheet(p):
    t, r, w, k = p["thickness"], p["inside_radius"], p["width"], p["k_factor"]
    if t <= 0 or r < 0 or w <= 0 or not 0.2 <= k <= 0.5:
        raise FeatureError("Check the sheet: thickness and width above zero, K factor from 0.2 to 0.5.")
    bends = [b for _, b in p["segments"][:-1]]
    if p["segments"][-1][1]:
        raise FeatureError("The last straight part cannot be followed by a bend.")
    if any(abs(b) >= 175 or abs(b) < 1e-6 for b in bends):
        raise FeatureError("Each bend must be more than 0 and less than 175 degrees.")
    setback = [(r + t) * math.tan(math.radians(abs(b)) / 2) if p["dimensions"] == "outside" else 0 for b in bends]
    straight = [length - (setback[i - 1] if i else 0) - (setback[i] if i < len(bends) else 0)
                for i, (length, _) in enumerate(p["segments"])]
    if min(straight) <= 0:
        raise FeatureError("A straight part is too short for its bends.")
    r = max(r, 1e-3)
    # The section runs in XZ. "lower" is the start side of the sheet.
    x = z = heading = 0.0
    low, high, flat_at, lines = [], [], 0.0, []

    def side(offset):
        return cq.Vector(x - offset * math.sin(heading), 0, z + offset * math.cos(heading))

    pieces = []
    for i, length in enumerate(straight):
        a0, b0 = side(0), side(t)
        x, z = x + length * math.cos(heading), z + length * math.sin(heading)
        pieces.append(("line", a0, side(0), b0, side(t)))
        flat_at += length
        if i < len(bends):
            angle = math.radians(bends[i])
            sign = 1 if angle > 0 else -1
            offset = t + r if sign > 0 else -r
            c = side(offset)
            begin = heading
            a0, b0 = side(0), side(t)
            ra, rb = abs(offset), abs(offset - t)

            def point(radius, h):
                return cq.Vector(c.x + sign * radius * math.sin(h), 0, c.z - sign * radius * math.cos(h))

            mid, heading = begin + angle / 2, begin + angle
            pieces.append(("arc", a0, point(ra, mid), point(ra, heading), b0, point(rb, mid), point(rb, heading)))
            x, z = point(ra, heading).x, point(ra, heading).z
            allowance = abs(angle) * (r + k * t)
            lines.append({"at": flat_at + allowance / 2, "start": flat_at, "end": flat_at + allowance,
                          "angle": bends[i], "radius": p["inside_radius"], "direction": "up" if sign > 0 else "down"})
            flat_at += allowance
    for piece in pieces:
        if piece[0] == "line":
            low.append(cq.Edge.makeLine(piece[1], piece[2]))
            high.append(cq.Edge.makeLine(piece[3], piece[4]))
        else:
            low.append(cq.Edge.makeThreePointArc(*piece[1:4]))
            high.append(cq.Edge.makeThreePointArc(*piece[4:7]))
    edges = [*low, cq.Edge.makeLine(low[-1].endPoint(), high[-1].endPoint()), *high[::-1],
             cq.Edge.makeLine(high[0].startPoint(), low[0].startPoint())]
    face = cq.Face.makeFromWires(cq.Wire.assembleEdges(edges))
    if not face.isValid():
        raise FeatureError("The sheet folds through itself.")
    solid = cq.Solid.extrudeLinear(face, cq.Vector(0, w, 0))
    expected = w * t * (sum(straight) + sum(abs(math.radians(b)) * (r + t / 2) for b in bends))
    if abs(volume(solid) - expected) > 1e-5 * expected:
        raise FeatureError("The sheet folds through itself.")
    return solid, {"length": flat_at, "width": w, "thickness": t, "kFactor": k, "bends": lines}


def material_of(settings):
    if not settings:
        return None
    base = {}
    if settings.get("material"):
        if settings["material"] not in MATERIALS:
            raise FeatureError(f"Unknown material: {settings['material']}")
        base = dict(zip(MATERIAL_FIELDS, MATERIALS[settings["material"]]))
    return {**base, **(settings.get("properties") or {})} or None
