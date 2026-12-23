"""Trusted CAD entrypoint. Execute generated modules only in an isolated, unprivileged VM."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import shutil
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    import cadquery as cq
    import trimesh

MAX_BYTES = 40 * 1024 * 1024


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")


def module_at(root: Path, relative: str):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or path.suffix != ".py":
        raise ValueError("Invalid module path")
    spec = importlib.util.spec_from_file_location(f"component_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ValueError("Module is not loadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def workspace_imports(root: Path):
    """Allow generated modules to share helpers without retaining stale imports.

    The trusted runtime runs each CAD operation in a fresh isolated process.
    Cleaning the workspace modules also makes repeated local builds faithful to
    that process boundary when a helper source changes.
    """
    resolved = root.resolve()
    original_path = sys.path[:]
    original_modules = set(sys.modules)
    original_bytecode = sys.dont_write_bytecode
    # Reused CAD workspaces can contain timestamp-valid bytecode for edited
    # helpers of the same size. Source must win on every candidate build.
    for cache in resolved.rglob("__pycache__"):
        if cache.is_symlink() or not cache.is_dir() or not cache.resolve().is_relative_to(resolved):
            continue
        for bytecode in cache.glob("*.pyc"):
            if bytecode.is_file() and not bytecode.is_symlink():
                bytecode.unlink()
    sys.dont_write_bytecode = True
    sys.path.append(str(resolved))
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path[:] = original_path
        sys.dont_write_bytecode = original_bytecode
        for name in set(sys.modules) - original_modules:
            module = sys.modules.get(name)
            locations = [getattr(module, "__file__", None)]
            locations.extend(getattr(module, "__path__", ()) or ())
            if any(path and Path(path).resolve().is_relative_to(resolved) for path in locations):
                sys.modules.pop(name, None)


def shape_of(value: Any) -> cq.Shape:
    import cadquery as cq

    if isinstance(value, cq.Assembly):
        return value.toCompound()
    if isinstance(value, cq.Workplane):
        shapes = [v for v in value.vals() if isinstance(v, cq.Shape)]
        if not shapes:
            raise ValueError("Workplane contains no shape")
        return cq.Compound.makeCompound(shapes) if len(shapes) > 1 else shapes[0]
    if isinstance(value, cq.Shape):
        return value
    raise ValueError("build() must return a Shape, Workplane, or Assembly")


def build(root: Path, output: Path) -> None:
    with workspace_imports(root):
        build_workspace(root, output)


def build_workspace(root: Path, output: Path) -> None:
    import cadquery as cq

    manifest = read_json(root / "manifest.json")
    definitions = {c["id"]: c for c in manifest["components"]}
    built: dict[str, Any] = {}
    visiting: set[str] = set()

    def component(cid: str):
        if cid in visiting:
            raise ValueError("Cyclic component dependency")
        if cid not in built:
            visiting.add(cid)
            definition = definitions[cid]
            dependencies = {d: component(d) for d in definition["dependencies"]}
            print(f"Forma component: {cid}; source: {definition['source']}", flush=True)
            module = module_at(root, definition["source"])
            value = module.build(dict(definition["parameters"]), dependencies)
            shape = shape_of(value)
            if shape.wrapped.IsNull():
                raise ValueError(f"Empty component {cid}")
            if not shape.isValid():
                raise ValueError(f"Invalid B-rep component {cid} from {definition['source']}; validate construction features before export")
            if isinstance(value, cq.Assembly):
                value.export(str(output / f"{cid}.step"), exportType="STEP")
            else:
                path = output / f"{cid}.step"
                cq.exporters.export(shape, str(path))
                if len(cq.importers.importStep(str(path)).solids().vals()) != len(shape.Solids()):
                    # Hollow parts can lose their solids in the plain exporter.
                    cq.Assembly(shape, name=cid).export(str(path), exportType="STEP")
            built[cid] = value
            visiting.remove(cid)
        return built[cid]

    for cid in definitions:
        component(cid)
    if manifest.get("nativeAssembly"):
        state = trusted_support("assembly_state")
        worlds, _solution = state.accepted_state(manifest, output)
        root_id = manifest["rootComponentId"]
        assembly = state.canonical_assembly(manifest, {cid: shape_of(value) for cid, value in built.items()}, worlds)
        assembly.export(str(output / f"{root_id}.step"), exportType="STEP")


def trusted_support(name):
    path = Path(__file__).with_name(name + ".py")
    spec = importlib.util.spec_from_file_location("forma_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def properties(shape: cq.Shape, kind: str) -> dict[str, Any]:
    if shape.wrapped.IsNull() or not shape.isValid():
        raise ValueError("Invalid B-rep geometry")
    box = shape.BoundingBox()
    bounds = [box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax]
    if not all(math.isfinite(n) for n in bounds) or max(abs(n) for n in bounds) > 1e7:
        raise ValueError("Non-finite or unsupported geometry bounds")
    solids = shape.Solids()
    if kind == "solid" and not solids:
        raise ValueError("Expected a closed solid")
    if kind == "solid" and any(s.Volume(tol=1e-9) <= 0 for s in solids):
        raise ValueError("Non-positive solid volume")
    if not shape.Faces():
        raise ValueError("Geometry must contain faces")
    return {
        "bounds": bounds,
        "dimensions": [box.xlen, box.ylen, box.zlen],
        "volumeMm3": sum(s.Volume(tol=1e-9) for s in solids),
        "areaMm2": shape.Area(),
        "solids": len(solids),
        "faces": len(shape.Faces()),
        "valid": True,
    }


def mesh_of(shape: cq.Shape, color: str) -> trimesh.Trimesh:
    import trimesh

    # OCCT attaches triangulations to the shape and uses their deflection in
    # later bounding boxes. Keep preview meshing off the inspection B-rep.
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    shape = shape.copy()
    # CadQuery's own mesher scales the tolerance with edge size; keep it absolute.
    BRepMesh_IncrementalMesh(shape.wrapped, 0.1, False, 0.15, True)
    vertices, faces = shape.tessellate(0.1, 0.15)
    if len(faces) > 1_000_000:
        raise ValueError("Preview exceeds one million triangles")
    rgba = [int(color[i : i + 2], 16) for i in (1, 3, 5)] + [255]
    mesh = trimesh.Trimesh(
        vertices=[[v.x, v.y, v.z] for v in vertices], faces=faces, process=False
    )
    mesh.visual.face_colors = rgba
    return mesh


def validate(root: Path, output: Path) -> None:
    """This operation runs in a NEW VM with STEP files but no generated source."""
    import cadquery as cq
    import numpy as np
    import trimesh

    manifest = read_json(root / "manifest.json")
    shapes: dict[str, cq.Shape] = {}
    report: dict[str, Any] = {
        "schemaVersion": 1,
        "units": "mm",
        "components": {},
        "artifacts": [],
    }
    scene = trimesh.Scene()
    for definition in manifest["components"]:
        cid = definition["id"]
        path = root / f"{cid}.step"
        if not path.exists() or path.stat().st_size > MAX_BYTES:
            raise ValueError("Missing or oversized STEP artifact")
        shape = cq.importers.importStep(str(path)).val()
        shapes[cid] = shape
        report["components"][cid] = properties(shape, definition["kind"])
        # Preserve STEP assembly hierarchy and labels after independent validation.
        shutil.copyfile(path, output / f"{cid}.step")
        single = trimesh.Scene()
        single.add_geometry(
            mesh_of(shape, definition["color"]), node_name=cid, geom_name=cid
        )
        (output / f"{cid}.glb").write_bytes(single.export(file_type="glb"))
        for kind in ("step", "glb"):
            artifact = output / f"{cid}.{kind}"
            report["artifacts"].append(
                {
                    "name": artifact.name,
                    "kind": kind,
                    "componentId": cid,
                    "bytes": artifact.stat().st_size,
                }
            )
    definitions = {c["id"]: c for c in manifest["components"]}
    instances = {i["id"]: i for i in manifest["instances"]}
    state = trusted_support("assembly_state")
    transforms, solution = state.accepted_state(manifest, output)
    root_id = manifest.get("rootComponentId")
    placement = state.verify_step_occurrences(shapes, manifest, transforms,
        step_path=root / f"{root_id}.step" if root_id else None)
    report["assemblyPlacement"] = placement
    if solution is not None:
        report["nativeAssembly"] = solution["validation"]
        write_json(output / "assembly.json", {
            "identity": read_json(root / "identity.json") if (root / "identity.json").exists() else {},
            **solution})
        report["artifacts"].append({"name": "assembly.json", "kind": "assembly", "componentId": None,
                                    "bytes": (output / "assembly.json").stat().st_size})
        # Inspection consumes the same solved placements as preview and STEP.
        solved_manifest = json.loads(json.dumps(manifest))
        for instance in solved_manifest["instances"]:
            iid = instance["id"]
            parent = instance.get("parentId")
            local = np.linalg.inv(transforms[parent]) @ transforms[iid] if parent else transforms[iid]
            instance["frame"] = {"position": local[:3, 3].tolist(), "rotation":
                state.Rotation.from_matrix(local[:3, :3]).as_euler("xyz", degrees=True).tolist()}
    else:
        solved_manifest = manifest

    if instances:
        # Non-leaf assembly nodes are groups. Individual parts retain stable instance IDs.
        parents = {i["parentId"] for i in instances.values()}
        for iid, instance in instances.items():
            if iid in parents:
                continue
            definition = definitions[instance["definitionId"]]
            scene.add_geometry(
                mesh_of(shapes[definition["id"]], definition["color"]),
                node_name=iid,
                geom_name=iid,
                transform=transforms[iid],
            )
    elif manifest["rootComponentId"]:
        cid = manifest["rootComponentId"]
        scene.add_geometry(
            mesh_of(shapes[cid], definitions[cid]["color"]),
            node_name=cid,
            geom_name=cid,
        )
    if not scene.geometry:
        raise ValueError("Define a root component or assembly instances for preview")
    root_id = manifest["rootComponentId"]
    if root_id and instances:
        # Reject manifest placements that disagree with the actual exported assembly extents.
        expected = np.array(report["components"][root_id]["bounds"]).reshape(2, 3)
        if not np.allclose(scene.bounds, expected, atol=0.2, rtol=1e-4):
            raise ValueError(
                "Assembly placements in manifest do not match the root STEP geometry"
            )
    (output / "preview.glb").write_bytes(scene.export(file_type="glb"))
    report["artifacts"].append(
        {
            "name": "preview.glb",
            "kind": "glb",
            "componentId": None,
            "bytes": (output / "preview.glb").stat().st_size,
        }
    )
    # This file comes from the coordinator through the trusted staging layer.
    # The validator receives no generated Python and reopens the STEP independently.
    if (root / "requirements.json").exists():
        import importlib.util
        spec = importlib.util.spec_from_file_location("forma_requirements", Path(__file__).with_name("requirements_check.py"))
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        report["requirements"] = checker.check_requirements(shapes, solved_manifest, read_json(root / "requirements.json"))
        report["allRequirementsVerified"] = bool(report["requirements"]) and all(c["status"] == "passed" for c in report["requirements"])
    # Produce a request-independent evidence inventory.  Reviewer and CAD
    # agents decide which facts matter for the current design; this trusted
    # runtime only measures the imported STEP geometry.
    import importlib.util
    inspection_path = Path(__file__).with_name("geometry_inspection.py")
    inspection_spec = importlib.util.spec_from_file_location("forma_geometry_inspection", inspection_path)
    inspector = importlib.util.module_from_spec(inspection_spec)
    inspection_spec.loader.exec_module(inspector)
    report["inspection"] = inspector.inspect_project(shapes, solved_manifest)
    report["inspection"]["resolvedFrames"] = {i["id"]:i["frame"] for i in solved_manifest.get("instances",[])}
    report["configurationExports"] = []
    for configuration in solved_manifest.get("configurations", []):
        posed = json.loads(json.dumps(solved_manifest))
        overrides = {item["instanceId"]:item["frame"] for item in configuration.get("frames",[])}
        for instance in posed["instances"]:
            instance["frame"] = overrides.get(instance["id"],instance["frame"])
        worlds = state.occurrence_transforms(posed)
        assembly = state.canonical_assembly(posed,shapes,worlds)
        name = "configuration-"+configuration["id"]+".step"
        path = output/name
        assembly.export(str(path),exportType="STEP")
        reopened = cq.importers.importStep(str(path)).val()
        properties(reopened,"assembly")
        configuration_shapes = {**shapes, root_id:reopened}
        checked = state.verify_step_occurrences(configuration_shapes,posed,worlds,step_path=path)
        report["configurationExports"].append({"id":configuration["id"],"artifact":name,
            "reopened":True,"placement":checked,"motionValidation":"unverified"})
        report["artifacts"].append({"name":name,"kind":"step","componentId":None,"bytes":path.stat().st_size})
    if (root / "identity.json").exists():
        report["identity"] = read_json(root / "identity.json")
    # An assembly without an occurrence inventory cannot yield a trustworthy
    # BOM. The geometry validator above rejects that inconsistency first.
    if placement["validatedOccurrences"]:
        bom_module = trusted_support("bom")
        bom = bom_module.generate_bom(solved_manifest,
            validated_occurrences=placement["validatedOccurrences"], identity=report.get("identity"))
        report["bom"] = bom
        write_json(output / "bom.json", bom)
        for mode in ("flat", "structured"):
            (output / f"bom-{mode}.csv").write_text(bom_module.csv_export(bom, mode), encoding="utf-8-sig")
        for name in ("bom.json", "bom-flat.csv", "bom-structured.csv"):
            report["artifacts"].append({"name": name, "kind": "bom", "componentId": None,
                                       "bytes": (output / name).stat().st_size})
    if manifest.get("drawings"):
        drawing_module = trusted_support("drawings")
        drawing_export = trusted_support("drawing_export")
        occurrence_shapes={iid:state.placed_shape(shapes[instances[iid]['definitionId']],transforms[iid])
                           for iid in placement['validatedOccurrences'] if iid in instances}
        if not instances and root_id in placement['validatedOccurrences']:
            occurrence_shapes[root_id]=shapes[root_id]
        document = drawing_module.generate_drawings(shapes, solved_manifest, report.get("identity"), report.get("bom"),
            occurrence_shapes=occurrence_shapes,validated_occurrences=placement['validatedOccurrences'])
        report["artifacts"].extend(drawing_export.export_drawings(document, output))
        report["drawings"] = document
        write_json(output / "drawings.json", document)
        report["artifacts"].append({"name": "drawings.json", "kind": "drawing", "componentId": None,
                                    "bytes": (output / "drawings.json").stat().st_size})
    if any(a["bytes"] > MAX_BYTES for a in report["artifacts"]):
        raise ValueError("Artifact exceeds 40 MB limit")
    # Bind each validated file to the exact bytes that the host will upload.
    from hashlib import file_digest

    for artifact in report["artifacts"]:
        with (output / artifact["name"]).open("rb") as content:
            artifact["sha256"] = file_digest(content, "sha256").hexdigest()
    write_json(output / "report.json", report)


def calculate_once(root: Path, path: str, result: Path) -> None:
    with workspace_imports(root):
        value = module_at(root, path).calculate()
    write_json(result, value)


def calculate(root: Path, output: Path, path: str) -> None:
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "MPLBACKEND": "Agg",
        "HOME": str(output.resolve()),
        "USERPROFILE": str(output.resolve()),
        "TEMP": str(output.resolve()),
        "TMP": str(output.resolve()),
    }
    if os.name == "nt" and "SystemRoot" in os.environ:
        environment["SystemRoot"] = os.environ["SystemRoot"]
    results = []
    for i in range(2):
        subprocess.run(
            [
                sys.executable,
                "-I",
                __file__,
                "calculate-once",
                "--root",
                str(root),
                "--output",
                str(output),
                "--path",
                path,
                "--index",
                str(i),
            ],
            check=True,
            timeout=120,
            env=environment,
        )
        results.append(read_json(output / f"calculation-{i}.json"))
    first, second = results
    if first != second:
        raise ValueError("Calculation is not reproducible across clean-process reruns")
    write_json(output / "calculation.json", {"result": first, "reproducible": True})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation", choices=["build", "validate", "measure", "calculate", "calculate-once", "studio"]
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--path", default="")
    parser.add_argument("--index", default="0")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.operation == "build":
        build(args.root, args.output)
    elif args.operation == "validate":
        validate(args.root, args.output)
    elif args.operation == "studio":
        trusted_support("studio").execute(args.root, args.output)
    elif args.operation == "measure":
        trusted_support("geometry_queries").execute(args.root,args.output,trusted_support)
    elif args.operation == "calculate-once":
        calculate_once(
            args.root, args.path, args.output / f"calculation-{args.index}.json"
        )
    else:
        calculate(args.root, args.output, args.path)


if __name__ == "__main__":
    main()
