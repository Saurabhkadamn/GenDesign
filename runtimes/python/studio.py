"""Design studio worker: one request file in, one result file out.

Runs only inside the isolated CAD worker. It never contacts a network or a
database; the API stages the request and reads back the listed files.
"""

from __future__ import annotations

from functools import cache
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cadquery as cq  # noqa: E402

import formulas  # noqa: E402
from feature_engine import Engine, FeatureError, Unfinished, material_of, volume  # noqa: E402
from steps import pack, unpack  # noqa: E402
from topology import ReferenceError_, describe  # noqa: E402

PALETTE = ("#9fb3c8", "#c8a27c", "#a9b88f", "#b79ac2", "#c98b8b", "#8fb8b0", "#c9b973", "#97a0ad")
VIEW = 3  # raise when the saved view data changes
ACTIONS = ("evaluate", "export", "inspect_file", "simulate", "draw")


def engine_for(model, root, cache, until=None):
    def progress(feature):
        print(f"Forma feature: {feature}", flush=True)  # names the culprit if the kernel crashes
    return Engine(model, files=root / "uploads", cache=cache, progress=progress, until=until)


def settings_for(model, body):
    return next((b for b in model.get("bodies", []) if b["id"] == body), {})


def placed(engine):
    """Everything visible in the assembly: placed copies, then bodies used once."""
    items, used = [], set()
    for number, instance in enumerate(engine.model.get("instances", [])):
        body = instance["body"]
        if body not in engine.bodies:
            continue
        used.add(body)
        position = engine.vector(instance.get("position", [0, 0, 0]), 3, "Position")
        rotation = engine.vector(instance.get("rotation", [0, 0, 0]), 3, "Rotation")
        location = cq.Location(*position, *rotation)
        items.append({"id": instance["id"], "body": body, "name": instance.get("name") or instance["id"],
                      "location": location, "shape": engine.bodies[body].shape.moved(location)})
    for index, (body, item) in enumerate(engine.bodies.items()):
        if body not in used:
            items.append({"id": body, "body": body, "name": settings_for(engine.model, body).get("name") or body,
                          "location": cq.Location(), "shape": item.shape})
    order = list(engine.bodies)
    for item in items:
        item["color"] = settings_for(engine.model, item["body"]).get("color") or \
            PALETTE[order.index(item["body"]) % len(PALETTE)]
    return items


def body_facts(engine):
    facts = {}
    for name, body in engine.bodies.items():
        box, size = body.shape.BoundingBox(), volume(body.shape)
        settings = settings_for(engine.model, name)
        material = material_of(settings)
        density = (material or {}).get("densityKgM3")
        facts[name] = {"name": settings.get("name") or name, "volumeMm3": size, "areaMm2": body.shape.Area(),
                       "massKg": size * 1e-9 * density if density else None, "material": (material or {}).get("name"),
                       "size": [box.xlen, box.ylen, box.zlen],
                       "bounds": [box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax],
                       "center": body.shape.Center().toTuple(), "faces": len(body.faces),
                       "solids": len(body.shape.Solids())}
    return facts


def boxes_touch(a, b, slack=1e-6):
    return not (a.xmin > b.xmax - slack or b.xmin > a.xmax - slack or a.ymin > b.ymax - slack
                or b.ymin > a.ymax - slack or a.zmin > b.zmax - slack or b.zmin > a.zmax - slack)


def interference(items, allowed=(), seconds=40):
    started, allowed = time.perf_counter(), {tuple(sorted(pair)) for pair in allowed}
    boxes, clashes, tested = [i["shape"].BoundingBox() for i in items], [], 0
    untested, late, broken = [], False, []  # pairs without an answer are named, so nobody takes them for "no overlap"
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            if not boxes_touch(boxes[a], boxes[b]):
                continue
            pair = tuple(sorted((items[a]["id"], items[b]["id"])))
            if time.perf_counter() - started > seconds:
                late = True
                untested.append(pair)
                continue
            try:
                shared = volume(items[a]["shape"].intersect(items[b]["shape"]))
            except Exception:
                broken.append(pair)
                untested.append(pair)
                continue
            tested += 1
            if shared > 1e-3:
                clashes.append({"a": items[a]["id"], "b": items[b]["id"], "names": [items[a]["name"], items[b]["name"]],
                                "volumeMm3": shared,
                                "allowed": pair in allowed})
    bad = [c for c in clashes if not c["allowed"]]
    if not untested:
        return {"status": "failed" if bad else "passed", "clashes": clashes, "pairsTested": tested}
    said = [f"The clash check failed on {broken[0][0]} and {broken[0][1]}{f' and {len(broken) - 1} more pairs' if len(broken) > 1 else ''}."] if broken else []
    said += ["The clash check ran out of time before every pair was tested."] if late else []
    return {"status": "not_checked", "clashes": clashes, "pairsTested": tested, "untested": [list(p) for p in untested],
            "message": " ".join(said)}


def measuring(engine, items, facts):
    """What rules and calculations can ask about the finished geometry."""
    table = {i["id"]: i for i in items}

    def body(name):
        if name not in facts:
            raise formulas.FormulaError(f"There is no body named '{name}'.")
        return facts[name]

    def shape(name):
        if name in table:
            return table[name]["shape"]
        if name in engine.bodies:
            return engine.bodies[name].shape
        raise formulas.FormulaError(f"There is no part named '{name}'.")

    def mass(name=None):
        rows = [facts[i["body"]] for i in items] if name is None else [body(name)]
        if any(r["massKg"] is None for r in rows):
            raise formulas.FormulaError("Choose a material first; the weight is unknown.")
        return sum(r["massKg"] for r in rows)

    def result(feature, key):
        entry = next((r for r in engine.report if r["id"] == feature), None)
        if entry is None or not isinstance(entry.get(key), (int, float)):
            raise formulas.FormulaError(f"'{feature}' has no result named '{key}'.")
        return entry[key]

    functions = {"volume": lambda n: body(n)["volumeMm3"], "area": lambda n: body(n)["areaMm2"], "mass": mass,
                 "size_x": lambda n: body(n)["size"][0], "size_y": lambda n: body(n)["size"][1],
                 "size_z": lambda n: body(n)["size"][2],
                 **{f"{side}_{axis}": (lambda n, k=i + 3 * j: body(n)["bounds"][k])
                    for j, side in enumerate(("min", "max")) for i, axis in enumerate("xyz")},
                 "gap": lambda a, b: shape(a).distance(shape(b)),
                 "overlap": lambda a, b: volume(shape(a).intersect(shape(b))), "result": result}
    functions = {name: cache(function) for name, function in functions.items()}  # a gap can take seconds to measure
    for function in functions.values():
        function.takes_names = True
    return functions


def run_calculations(engine, functions):
    """Engineering calculations, line by line. They run again after every change, so they are never out of date."""
    done, results = {}, []
    for item in engine.model.get("calculations", []):
        known, lines = {}, []
        for line in item.get("lines", []):
            row = {k: line.get(k) or "" for k in ("name", "expression", "unit", "note")}
            try:
                if line["name"] in engine.values or not formulas.NAME.match(line["name"]) or line["name"] in formulas.RESERVED:
                    raise formulas.FormulaError(f"'{line['name']}' is already in use or cannot be a name. Choose another.")
                row["value"] = known[line["name"]] = float(formulas.evaluate(line["expression"], {**engine.values, **known}, functions))
            except Exception as exc:
                row["message"] = str(exc)[:300]
            lines.append(row)
        done[item["id"]] = known
        results.append({"id": item["id"], "title": item.get("title") or item["id"], "note": item.get("note") or "",
                        "ok": all("value" in row for row in lines), "lines": lines})

    def calc(calculation, line):
        if line not in done.get(calculation, {}):
            raise formulas.FormulaError(f"There is no calculation result '{line}' in '{calculation}'.")
        return done[calculation][line]
    calc.takes_names = True
    return results, {**functions, "calc": calc}


def run_checks(engine, functions):
    """Engineering rules written as formulas over the finished geometry."""
    checks = []
    for check in engine.model.get("checks", []):
        entry = {"id": check["id"], "name": check.get("name") or check["id"], "expression": check["expression"],
                 "source": check.get("source") or ""}
        try:
            entry["status"] = "passed" if formulas.evaluate(check["expression"], engine.values, functions) else "failed"
            for sign in (">=", "<=", "==", "!=", ">", "<"):
                if check["expression"].count(sign) == 1 and " and " not in check["expression"] and " or " not in check["expression"]:
                    left, right = check["expression"].split(sign)
                    entry["actual"] = formulas.evaluate(left, engine.values, functions)
                    entry["limit"] = formulas.evaluate(right, engine.values, functions)
                    break
        except Exception as exc:
            entry.update(status="not_checked", message=str(exc)[:300])
        checks.append(entry)
    return checks


def summary(engine):
    facts = body_facts(engine)
    items = placed(engine)
    problems = [r for r in engine.report if r["status"] == "error"]
    calculations, functions = run_calculations(engine, measuring(engine, items, facts))
    return items, {
        "ok": not problems and bool(engine.bodies), "parameters": engine.values, "features": engine.report,
        "bodies": facts, "calculations": calculations, "checks": run_checks(engine, functions),
        "interference": interference(items, engine.model.get("allowedOverlaps", [])),
        "instances": [{k: i[k] for k in ("id", "body", "name", "color")} for i in items],
        "bom": bill(items, facts), "flats": engine.flats, "metadata": engine.metadata,
        "totalMassKg": (sum(facts[i["body"]]["massKg"] for i in items)
                        if items and all(facts[i["body"]]["massKg"] is not None for i in items) else None)}


def bill(items, facts):
    rows = {}
    for item in items:
        row = rows.setdefault(item["body"], {"body": item["body"], "name": facts[item["body"]]["name"], "quantity": 0,
                                             "material": facts[item["body"]]["material"],
                                             "massEachKg": facts[item["body"]]["massKg"]})
        row["quantity"] += 1
    return list(rows.values())


def compare(before, after):
    """What an edit changed, in terms an engineer checks."""
    def table(rows, key="id"):
        return {r[key]: r for r in rows}

    def differ(a, b):
        """The last digit of a measured number may change when a shape is saved and read again."""
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
        return a != b

    lines = {"parameters": [], "features": [], "bodies": [], "checks": []}
    for name in sorted(set(before["parameters"]) | set(after["parameters"])):
        a, b = before["parameters"].get(name), after["parameters"].get(name)
        if a is None or b is None or abs(a - b) > 1e-9:
            lines["parameters"].append({"name": name, "before": a, "after": b})
    old, new = table(before["features"]), table(after["features"])
    for fid in [*old, *(k for k in new if k not in old)]:
        a, b = old.get(fid), new.get(fid)
        if a is None or b is None or a["status"] != b["status"]:
            lines["features"].append({"id": fid, "before": a and a["status"], "after": b and b["status"],
                                      "message": (b or {}).get("message")})
    for name in [*before["bodies"], *(k for k in after["bodies"] if k not in before["bodies"])]:
        a, b = before["bodies"].get(name), after["bodies"].get(name)
        if a is None or b is None or abs(a["volumeMm3"] - b["volumeMm3"]) > 1e-6 * a["volumeMm3"] \
                or math.dist(a["bounds"], b["bounds"]) > 1e-6:
            lines["bodies"].append({"id": name, **{f"{key}{word}": row and row[key] for word, row in
                                    (("Before", a), ("After", b)) for key in ("volumeMm3", "massKg", "size")}})
    old, new = table(before["checks"]), table(after["checks"])
    for cid in [*old, *(k for k in new if k not in old)]:
        a, b = old.get(cid), new.get(cid)
        if a is None or b is None or a["status"] != b["status"] or differ(a.get("actual"), b.get("actual")):
            lines["checks"].append({"id": cid, "name": (b or a)["name"], "before": a and a["status"],
                                    "after": b and b["status"], "actualBefore": a and a.get("actual"),
                                    "actualAfter": b and b.get("actual"), "limit": (b or a).get("limit")})
    def results(report):
        return {(c["id"], row["name"]): (c["title"], row) for c in report.get("calculations", []) for row in c["lines"]}
    old, new = results(before), results(after)
    lines["calculations"] = [{"id": key[0], "title": title, "name": key[1], "unit": row["unit"], "after": row.get("value"),
                              "before": old[key][1].get("value") if key in old else None}
                             for key, (title, row) in new.items()
                             if key not in old or differ(old[key][1].get("value"), row.get("value"))]
    lines["newClashes"] = [c for c in after["interference"]["clashes"] if not c["allowed"] and not any(
        {c["a"], c["b"]} == {o["a"], o["b"]} for o in before["interference"]["clashes"])]
    lines["newProblems"] = [c for c in lines["checks"] if c["after"] == "failed" and c["before"] != "failed"]
    return lines


def view_file(engine, name):
    key = engine.keys.get("body:" + name)
    return engine.steps.folder / "view" / f"{key}-{VIEW}.npz" if engine.steps and key else None


def write_view(engine, items, output):
    """GLB for display plus the face and edge facts needed to click on geometry."""
    import numpy as np
    import trimesh
    from interop import recognise, triangulate

    def look(name, body):
        """Triangles, faces and edges of one part. Every edit needs them, so unchanged parts come from the cache."""
        saved = view_file(engine, name)
        if saved and saved.exists():
            try:
                with np.load(saved, allow_pickle=False) as data:
                    return data["vertices"], data["triangles"], json.loads(str(data["facts"]))
            except (OSError, ValueError, KeyError):
                pass  # a damaged entry is only slower
        vertices, triangles, facts = inspect(body)
        if saved:
            saved.parent.mkdir(parents=True, exist_ok=True)
            draft = saved.with_name(f"{os.getpid()}-{saved.name}")
            np.savez(draft, vertices=vertices, triangles=triangles, facts=json.dumps(facts, default=plain))
            try:
                draft.replace(saved)
            except OSError:
                draft.unlink(missing_ok=True)
        return vertices, triangles, facts

    def inspect(body):
        vertices, triangles, ranges = triangulate(body.shape)
        faces = []
        for number, ((start, count), info, owner, face) in enumerate(zip(ranges, body.infos, body.owners, body.faces)):
            if "hole" not in info:
                from topology import hollow
                info["hole"] = hollow(face, info)
            faces.append({"start": start, "count": count, "feature": owner, "kind": info["kind"],
                          "center": info["center"], "area": info["area"], "hole": info["hole"],
                          "ref": describe(body, "face", number),  # a click or the AI can use it as it is
                          **{k: info[k] for k in ("normal", "axis", "radius") if k in info}})
        edges = []
        for number, (edge, near, info) in enumerate(body.edges):
            steps = 1 if info["kind"] == "line" else 24
            edges.append({"points": [[round(c, 4) for c in edge.positionAt(i / steps).toTuple()] for i in range(steps + 1)],
                          "features": sorted({body.owners[f] for f in near}), "kind": info["kind"],
                          "length": info["length"], "center": info.get("mid", info["center"]),
                          "ref": describe(body, "edge", number),
                          **{k: info[k] for k in ("direction", "radius") if k in info}})
        return np.asarray(vertices), np.asarray(triangles), {"faces": faces, "edges": edges, "recognised": recognise(body)}

    scene, topology = trimesh.Scene(), {"bodies": {}, "instances": {}}
    for name, body in engine.bodies.items():
        vertices, triangles, topology["bodies"][name] = look(name, body)
        for item in items:
            if item["body"] != name:
                continue
            mesh = trimesh.Trimesh(vertices, triangles, process=False)
            mesh.vertex_normals  # exported with the mesh for smooth shading
            rgb = [int(item["color"][i:i + 2], 16) for i in (1, 3, 5)]
            mesh.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=[*rgb, 255], metallicFactor=0.1, roughnessFactor=0.7))
            t = item["location"].wrapped.Transformation()
            matrix = np.eye(4)
            matrix[:3] = [[t.Value(r, c) for c in range(1, 5)] for r in range(1, 4)]
            scene.add_geometry(mesh, node_name=item["id"], geom_name=item["id"], transform=matrix)
            topology["instances"][item["id"]] = {"body": name, "matrix": matrix.T.ravel().tolist()}
    (output / "preview.glb").write_bytes(scene.export(file_type="glb", include_normals=True))
    (output / "topology.json").write_text(json.dumps(topology, default=plain), encoding="utf-8")
    return ["preview.glb", "topology.json"]


def pack_steps(engine, target, always=False):
    """Finished work for the next machine. A problem here must never spoil a finished design."""
    if not engine.steps:
        return False
    try:
        return pack(engine.steps, [engine.keys[f["id"]] for f in engine.report if f["status"] == "ok"],
                    [path for path in (view_file(engine, name) for name in engine.bodies) if path], target, always)
    except (OSError, ValueError, KeyError) as exc:
        print(f"The finished steps were not packed: {type(exc).__name__}", flush=True)
        target.unlink(missing_ok=True)
        return False


def plain(value):
    """numpy scalars and arrays come out of the mesh and solver code."""
    return value.tolist()


def execute(root, output):
    root, output = Path(root), Path(output)
    request = json.loads((root / "studio.json").read_text(encoding="utf-8"))
    action = request.get("action")
    if action not in ACTIONS:
        raise ValueError("Unknown studio action")
    folder = os.environ.get("FORMA_CACHE_DIR")
    folder = Path(folder) / request["cacheScope"] if folder and str(request.get("cacheScope", "")).isalnum() else None
    started, files, engine = time.perf_counter(), [], None
    try:
        if action == "inspect_file":
            from interop import inspect_file
            result = inspect_file(root / "uploads" / Path(request["file"]).name)
        else:
            if folder and (root / "uploads/steps.zip").is_file():  # only a new machine gets it
                unpack(root / "uploads/steps.zip", folder)
            limit = request.get("seconds")  # a run that needs longer continues in the next one, instead of being stopped
            engine = engine_for(request["model"], root, folder, started + 0.6 * limit if limit else None)
            engine.rebuild()
            if limit and engine.worked and time.perf_counter() - started > 0.4 * limit:
                raise Unfinished(len(engine.report), len(engine.report))  # what comes now gets the full time
            items, result = summary(engine)
            if action == "evaluate":
                if request.get("before"):  # the saved report of the open design
                    result["changes"] = compare(request["before"], result)
                if engine.bodies and request.get("view", True):
                    files = write_view(engine, items, output)
            elif not result["ok"]:
                raise FeatureError("Fix the failing features first: " + ", ".join(
                    r["name"] for r in result["features"] if r["status"] == "error"))
            elif action == "export":
                from interop import export
                result["exports"] = export(items, output, request["formats"], request.get("name", "design"), engine.flats)
                files = [e["name"] for e in result["exports"] if e["name"]]
            elif action == "draw":
                from studio_drawings import draw
                result["sheets"], files = draw(engine, items, request["model"].get("drawings", []), output, request.get("name", "Design"))
            else:
                from simulation import run_study
                result["study"], files = run_study(engine, request["study"], output)
        result = {"status": "done", **result}
    except Unfinished as exc:
        result, files = {"status": "unfinished", "done": exc.done, "total": exc.total}, []
    except (FeatureError, ReferenceError_, formulas.FormulaError, ValueError) as exc:
        result = {"status": "failed", "message": str(exc)[:2000]}
        files = []
    if engine and request.get("share"):
        result["steps"] = pack_steps(engine, output / "steps.zip", result["status"] == "unfinished")
    result["files"] = [{"name": n, "bytes": (output / n).stat().st_size} for n in files]
    result["seconds"] = round(time.perf_counter() - started, 3)
    (output / "studio-result.json").write_text(json.dumps(result, allow_nan=False, default=plain), encoding="utf-8")


if __name__ == "__main__":
    execute(sys.argv[1], sys.argv[2])
