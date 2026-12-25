# Scripts

| Script | What it does |
| --- | --- |
| `generate_contracts.py` | Writes the API description that browser types are generated from (`npm run contracts`) |
| `local/start.mjs` | Starts everything on one computer (`npm run local`) |
| `local/stack.mjs` | The small local database, sign-in and file storage used by `start.mjs` and the tests |
| `local/smoke.mjs` | Checks the whole Studio against a running local app |
| `local/try-model.mjs` | Asks the connected AI model for real designs and reports time, failed rules and cost |
| `local/try-model.mjs --set=hard` | The same with five hard published problems from five industries (`fixtures/hard-tests.json`), each with one hard change |
| `local/hard_checks.py` | Judges those designs with its own formulas, never with the numbers of the app |
| `release/qualify_runtime_snapshot.py` | Builds and tests the hosted CAD engine image (`npm run runtime:snapshot`) |
| `release/test_server_package.sh` | Tests the containers for your own server from start to end. GitHub runs it (`.github/workflows/server-package.yml`) |
| `release/select_production_model.py` | Tests and activates an AI model on a deployment |
| `release/verify_application_release.py`, `verify_drawing_release.py` | Check a hosted release from start to end |
| `release/assembly_release_acceptance.py`, `verify_downloaded_assembly.py` | Build and independently check a 60-part assembly |
| `release/design_acceptance.py` | Runs the design briefs in `fixtures/` on a deployment |

Scripts in `release/` use the hosted service and can cost money. They need private settings that are not in this repository.
