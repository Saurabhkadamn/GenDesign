# Design Studio

A design is a list of features, parameters, parts, rules and studies. People change it by chat, by clicking a face or
edge, or in the feature tree. All three send the same edits, and Shapevio saves a version only when the whole design rebuilds.

## Try it on your computer

```powershell
$env:FORMA_CAD_PYTHON = "<python with the packages from runtimes/python/pyproject.toml>"
npm run local
```

This starts the web app, API, CAD worker and a small local database. Open http://127.0.0.1:3000 and sign in with the
account in `.forma-local/account.json`. To chat, connect an AI model under Settings, Models. Without one, the tree, clicking,
rules, simulation, import and export still work. `node scripts/local/smoke.mjs` checks the whole flow.

## What it does

| Area | Supported |
| --- | --- |
| Features | 26: sketches with constraints, extrude, revolve, sweep, loft, holes, fillets, shells, draft, patterns, gears, bent sheet, direct edits on imported solids, and code for special shapes |
| Assemblies | several parts, copies, parts list, mass, clash check |
| Rules | formulas that must stay true, for example thread length or running gap |
| Simulation | strength, vibration, buckling, heat |
| Drawings | sheets for one part or the whole design: front, top, right, 3D and section views, dimensions with tolerances, datums and GD&T, notes, parts list; PDF, DXF and SVG. Dimensions are tied to faces, so "Update drawing" follows a changed design |
| Parts list | part number, revision, description, material, weight; CSV for Excel |
| Calculations | formulas that use parameters and measured sizes, worked out again after every change, and usable in rules as `calc(id, line)` |
| Import | STEP, IGES, BREP; meshes STL, 3MF, OBJ, PLY, OFF, GLB; DXF; pictures up to 5 MB, shown to AI models that can read images. PDF drawings with real text (a scan has none; upload it as a picture). A written brief as TXT or MD |
| Export | STEP, STEP AP242, IGES, BREP, STL, 3MF, OBJ, GLB, flat pattern DXF, 2D views DXF |

## Limits to tell customers

- Imported files carry shape, not the history from the other CAD program. STEP, IGES and BREP become editable solids: faces
  can be moved or removed and holes resized. STL, 3MF, OBJ and GLB are meshes, so they are for reference and measuring.
- Native SOLIDWORKS and CATIA files cannot be opened. Export STEP from those programs.
- Drawings are drafts until an engineer approves them. A new version needs "Update drawing" before its sheets can be downloaded.
- Units in calculations are labels. Work in mm, N, MPa and kg; Shapevio does not convert or check them.
- Simulation is linear: small movements, elastic material, one part at a time. No contact between parts, plastic behaviour,
  fatigue, impact or fluid flow. Each study runs at two resolutions and says when a number has not settled.
- Results support early decisions. They do not replace approval by a qualified engineer.

## Where the code is

| Part | Place |
| --- | --- |
| Geometry, rules, import, export | `runtimes/python/studio.py`, `feature_engine.py`, `topology.py`, `interop.py` |
| Drawings | `runtimes/python/studio_drawings.py`, `drawings.py`, `drawing_export.py`, `bom.py` |
| Simulation | `runtimes/python/simulation.py`, `cut_cells.py` |
| Versions, jobs, chat | `apps/api/forma_api/studio/` |
| Screen | `apps/web/src/components/studio/`; projects page and settings in `home.tsx` |
| Own server | `deploy/onprem/` |
