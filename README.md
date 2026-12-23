# Shapevio

**[Open the live app](https://forma-cad-eosin.vercel.app/)** · [Project architecture and current limitations](docs/CLOUD_VERIFICATION.md)

Shapevio (earlier called Forma) is a CAD application in the browser. You describe a part or machine in chat, click the 3D model, or edit the feature tree. Each change is rebuilt and checked, and you get the 3D model, drawings, a parts list, calculations, simulation and files for other CAD programs. The engineer remains responsible for reviewing dimensions, fit, strength, and manufacturability before using a design.

## Try the hosted app

This is a shared testing workspace: other visitors can see its projects, so **do not enter private designs or personal information**. The demo has a daily limit to bound cloud and model usage.

1. Open the [live Shapevio workspace](https://forma-cad-eosin.vercel.app/) and sign in with the reviewer account below.
2. Create a project and ask for a simple part, for example: “Create an 80 × 50 × 6 mm mounting plate with four Ø6 mm through-holes at X = ±30 mm and Y = ±15 mm, and R3 outer corners.”
3. The project opens in the Design Studio. Look at the 3D model, ask for a change in the same chat, make a drawing, then download STEP or other files under Import / export.

**Reviewer account:** Email: `forma.public.demo@example.com` · Password: `ngsa0Jr-R3zLhVyqh-pYZLR1`. There is no self-signup flow.

If the shared run allowance has been used, try later or [contact the maintainer](https://github.com/Saurabhkadamn) for individual access. A healthy website does not guarantee that an AI provider or CAD build will succeed for every request.

## Design Studio

Every project opens in the Studio: 3D model with an editable feature tree, drawings, parts list, calculations, design rules,
simulation, and import and export. See
[what it does and its limits](docs/DESIGN_STUDIO.md). To run Shapevio on your own server with your own AI model, see
[deploy/onprem](deploy/onprem/README.md).

## How Shapevio is built

| Layer | Responsibility |
| --- | --- |
| `apps/web` | Next.js projects page, Design Studio, settings and Web Analytics. |
| `apps/api` | Python FastAPI routes, accounts, projects, model settings, run admission and artifacts. |
| LangGraph | Engineering triage, optional calculation/approval, CAD generation, repair and publication state. Checkpoints are stored in Supabase Postgres. |
| Vercel Workflow | Advances graph work after the HTTP request finishes; human pauses resume through the API. |
| Vercel Sandbox | Runs generated CadQuery code away from the API process and exports STEP/GLB. |
| Supabase | Authentication, project and run records, private artifacts and graph checkpoints. |
| LangSmith | Server-side traces for diagnosing model and graph behavior. |

The frontend never receives model provider keys, database secrets or sandbox credentials. Model connections are configured by an administrator. The model can produce plausible geometry that still misses a requested constraint; the UI and downloadable files are **draft engineering outputs**, not certification of safety or manufacture. See the [architecture and limitations page](docs/CLOUD_VERIFICATION.md) for the current verification boundary.

## Development

The repository is a Vercel Services project: `/api/*` routes to Python and the remaining paths route to Next.js. To run everything on your own computer without cloud services, use `npm run local` as described in [the Studio guide](docs/DESIGN_STUDIO.md). More: [documentation](docs/README.md), [scripts](scripts/README.md) and [code standards](CONTRIBUTING.md).

```sh
npm ci
npm run typecheck
npm test
npm run lint
uv sync --project apps/api
uv run --project apps/api pytest apps/api/tests
```

Browser contracts are generated from FastAPI's OpenAPI schema with `npm run contracts`. Never commit local `.env` files or service credentials.
