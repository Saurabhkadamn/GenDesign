# Shapevio on your own server

Designs, files, simulations and AI requests stay on your network. Nothing is sent to the makers of Shapevio.

> **Status:** the whole flow is tested on Windows without containers. GitHub builds these containers and runs the same tests in them
> with a real Supabase (`scripts/release/test_server_package.sh`). Images are published only when all of them pass.

Database in Supabase online, on a server at AWS? See [../aws](../aws/README.md).

## What runs

| Part | Job | Network |
| --- | --- | --- |
| web | the pages people use | only the API |
| api | accounts, designs, jobs, talking to your AI model | Supabase and your model server |
| cad-worker | geometry, simulation, file import and export | **none** |
| Supabase (self-hosted) | database, sign-in, files | yours |

The CAD worker runs each job as a separate user without rights, with time, memory and process limits. Requests and
results go through a shared folder, so generated code has no way out.

## Install

You need a Linux server with Docker, about 8 CPU cores and 16 GB of memory (more for large simulations), and internet
access during the build only.

1. Install self-hosted Supabase with its official Docker guide, and replace every default password and key it lists.
2. `cp .env.example .env` and fill it in. `SUPABASE_PUBLIC_URL` is the address browsers use for file downloads.
3. `docker compose pull` (or `docker compose build` to make the images yourself)
4. `docker compose up -d`
5. `docker compose exec api python create_admin.py`
6. Put your company's HTTPS proxy in front of `127.0.0.1:3000` and of the Supabase storage address. Without one, set
   `COMPOSE_PROFILES=https` and `SITE_ADDRESS` in `.env`; the package then handles HTTPS for the site itself.

No internet on the server? Build elsewhere, then move the images with `docker save` and `docker load`.

## Connect your own AI model

Sign in as administrator, open Settings, Models, and choose your server under **Your own server**. Any server with that interface and tool
calling works, for example vLLM, Ollama or LM Studio.

- Base URL: for example `http://ollama:11434/v1`
- API key: leave blank if your server has none
- Plain `http` is accepted only for hosts in `FORMA_PRIVATE_MODEL_HOSTS`; every other address must use `https`
- Press **Test**, then **Activate**. The test checks that the model can call tools

Small models make more mistakes. Shapevio never saves a design that does not rebuild, but a weak model may give up more often.

## Operate

- **Update:** get the new version, then `docker compose pull && docker compose up -d`. Database changes run by themselves.
- **Back up:** the Supabase database, its storage folder, and `MODEL_ENCRYPTION_KEY`. The `work` and `cad` volumes hold only
  temporary data.
- **Restart:** a job that was running continues from its last saved step.
- **Daily tasks:** a copy of the database and the payments check run by themselves once a day.
- **One API container only.** Background jobs run inside it.
- **Logs:** `docker compose logs -f api cad-worker`
