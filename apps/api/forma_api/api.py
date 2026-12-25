"""Python HTTP application routes. No model inference runs inside a chat request."""
import asyncio
import json
import os
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from . import db, models, repository as repo
from .accounts import confirmed, refuse_older_engine
from .config import settings
from .contracts import AppSettings, ChatRequest, ResumeRequest, SessionView, TERMINAL, Project, WorkspaceState, Run, ModelConfigView, ModelOptions
from .security import clear_session, decrypt_secret_set, encrypt_secret, encrypt_secret_set, require_profile, same_origin, set_session, signed_in
from .providers.openai_compatible import base_url as compatible_base_url, is_private_endpoint
from .providers.capabilities import validate_candidate
from .drawing_contracts import DrawingRequest, DrawingSubmission

router = APIRouter(prefix="/api")


def scheduled(request: Request):
    """Only the scheduler knows this secret."""
    import hmac
    secret = os.getenv('CRON_SECRET','')
    if not secret or not hmac.compare_digest(request.headers.get('authorization','').encode(), ('Bearer '+secret).encode()):
        raise HTTPException(401,'Unauthorized')


@router.get('/maintenance/daily')
async def daily(request: Request):
    """Everything that runs once a day. One failed task never stops the others."""
    scheduled(request)
    return await daily_tasks()


async def daily_tasks():
    from . import alerts, backup, payments
    done = {}
    for name, task in (('research', research_dispatch), ('payments', payments.sync_all), ('backup', backup.make)):
        try:
            done[name] = await task()
        except Exception as exc:
            await alerts.report(f'daily task: {name}', type(exc).__name__)
            done[name] = 'failed'
    return done


@router.get('/admin/health')
async def health(request: Request, response: Response):
    """The last errors and the daily copies of the database, with links that work for ten minutes."""
    from . import backup
    from .studio.service import public_storage
    await require_profile(request, response, admin=True)
    copies = await backup.names()
    paths = [f'{backup.FOLDER}/{name}' for name in copies]
    signed = await db.storage('object/sign/cad-private', 'POST', body={'expiresIn': 600, 'paths': paths}) if paths else []
    return {'errors': await db.rest('app_errors', params={'select': 'place,kind,created_at', 'order': 'id.desc', 'limit': 20}),
            'backups': [{'name': name, 'url': public_storage(row['signedURL']) + f'&download=backup-{name}'} for name, row in zip(copies, signed)]}


@router.get('/maintenance/research-dispatch')
async def reconcile_research_dispatch(request: Request):
    scheduled(request)
    return await research_dispatch()


async def research_dispatch():
    if os.getenv('FORMA_RESEARCH_RECONCILIATION','false').lower()!='true':
        return {'enabled':False}
    from .services.dispatch import reconcile_prepared_dispatches
    return {'enabled':True,'dispatches':await reconcile_prepared_dispatches()}


async def body(request: Request, maximum=180000):
    if "application/json" not in request.headers.get("content-type", ""):
        raise HTTPException(415, "JSON required.")
    chunks, length = [], 0
    async for chunk in request.stream():
        length += len(chunk)
        if length > maximum:
            raise HTTPException(413, "Request body is too large.")
        chunks.append(chunk)
    try:
        value = json.loads(b"".join(chunks))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid JSON object.") from None


def text(data: dict, key: str, minimum=1, maximum=100):
    value = data.get(key)
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise HTTPException(400, f"Invalid {key}.")
    return value if key in ("password", "apiKey") else value.strip()


@router.get("/session", response_model=SessionView)
async def session(request: Request, response: Response):
    if not settings().configured:
        return {"configured": False, "profile": None}
    try:
        user, _ = await signed_in(request, response)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return {"configured": True, "profile": None}
    profile = await db.one("profiles", {"id": f"eq.{user['id']}"}, required=False)
    if not profile and confirmed(user):
        return {"configured": True, "profile": None, "setup": {"email": user["email"]}}
    if not profile or not profile["active"]:
        raise HTTPException(403, "This account is not active. Contact your administrator.")
    return {"configured": True, "profile": profile}


@router.get("/runs/{run_id}/events")
async def events(run_id: str, request: Request, response: Response):
    profile = await require_profile(request, response)
    await repo.owned_run(run_id, profile["id"])
    try:
        cursor = max(0, int(request.headers.get("last-event-id", request.query_params.get("after", "0"))))
    except ValueError:
        raise HTTPException(400, "Invalid event cursor.") from None

    async def stream():
        nonlocal cursor
        for index in range(100):
            if await request.is_disconnected():
                break
            if index % 10 == 0:
                current_profile = await db.one("profiles", {"id": f"eq.{profile['id']}"})
                if not current_profile["active"] or current_profile["must_change_password"]:
                    return
            rows = await db.rest("run_events", params={"run_id": f"eq.{run_id}", "id": f"gt.{cursor}", "order": "id.asc", "limit": 100})
            for row in rows:
                cursor = row["id"]
                yield f"id: {cursor}\nevent: progress\ndata: {json.dumps(row)}\n\n"
            current = await db.one("runs", {"id": f"eq.{run_id}", "select": "status"})
            if current["status"] in TERMINAL:
                yield f"event: terminal\ndata: {json.dumps({'status': current['status']})}\n\n"
                return
            yield ": heartbeat\n\n"
            await asyncio.sleep(1)
    # Retain any refreshed session cookies on this streaming response.
    result = StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
    result.raw_headers.extend((k, v) for k, v in response.raw_headers if k == b"set-cookie")
    return result


@router.get("/projects", response_model=list[Project])
async def projects(request: Request, response: Response):
    return await dispatch("projects", request, response)


@router.get("/projects/{project_id}", response_model=WorkspaceState)
async def project_workspace(project_id: str, request: Request, response: Response):
    return await dispatch(f"projects/{project_id}", request, response)


@router.get("/runs/{run_id}", response_model=Run)
async def get_run(run_id: str, request: Request, response: Response):
    return await dispatch(f"runs/{run_id}", request, response)


@router.get('/runs/{run_id}/draft-artifact')
async def draft_artifact(run_id: str, name: str, candidate: str, request: Request, response: Response):
    profile = await require_profile(request,response)
    run = await repo.owned_run(run_id,profile['id'])
    from .services.drafts import signed_download
    return await signed_download(run,name,candidate)


@router.post('/projects/{project_id}/briefs', status_code=201)
async def store_brief(project_id: str, request: Request, response: Response):
    same_origin(request)
    profile = await require_profile(request,response)
    project_id = repo.identifier(project_id)
    await repo.owned_project(project_id,profile['id'])
    if profile.get('is_public_demo'):
        raise HTTPException(403,'Stored research briefs are not enabled for public demo accounts.')
    await refuse_older_engine(profile)
    data = await body(request,1_200_000)
    title = text(data,'title',1,200)
    content = text(data,'content',1,1_000_000)
    key = repo.identifier(text(data,'idempotencyKey',1,100))
    from .project_record import append_record
    record = await append_record({'project_id':project_id},'source','brief:'+key,
        {'type':'brief_document','title':title,'content':content,'role':'user','authorId':profile['id']})
    return {'sourceId':record['id'],'title':title,'characters':len(content)}


@router.post('/projects/{project_id}/revisions/{revision_id}/accept')
async def accept_engineering_revision(project_id: str, revision_id: str, request: Request, response: Response):
    same_origin(request)
    profile = await require_profile(request,response)
    if profile.get('is_public_demo'):
        raise HTTPException(403,'Public demo accounts cannot record engineering acceptance.')
    data = await body(request,10000)
    await db.rpc('accept_engineering_revision',{'p_project':repo.identifier(project_id),
        'p_revision':repo.identifier(revision_id),'p_actor':profile['id'],
        'p_decision':text(data,'decision',8,4000)})
    return {'acceptanceState':'accepted'}


@router.post("/projects/{project_id}/drawings", response_model=DrawingSubmission, status_code=202)
async def submit_drawings(project_id: str, request: Request, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    same_origin(request)
    profile = await require_profile(request, response)
    project_id = repo.identifier(project_id)
    await repo.owned_project(project_id, profile['id'])
    await refuse_older_engine(profile)
    if os.getenv('VERCEL') == '1' and not os.getenv('SUPABASE_DATABASE_URL'):
        raise HTTPException(503, 'Drawing job checkpoint storage is not configured.')
    payload = DrawingRequest.model_validate(await body(request, 180000))
    await db.one('revisions', {'id':f'eq.{payload.baseRevisionId}', 'project_id':f'eq.{project_id}'})
    snapshot = await repo.load_snapshot(str(payload.baseRevisionId))
    from .contracts import Snapshot
    sheets = [sheet.model_dump() for sheet in payload.sheets]
    snapshot['manifest']['drawings'] = sheets
    Snapshot.model_validate(snapshot)
    app_settings = await db.one('app_settings', {'id':'eq.true'})
    if app_settings['settings']['emergencyStop']:
        raise HTTPException(423, 'New work is paused by the administrator.')
    run_id = await db.rpc('submit_drawing_run', {'p_project':project_id,'p_owner':profile['id'],
        'p_base':str(payload.baseRevisionId),'p_key':str(payload.idempotencyKey),
        'p_environment':settings().environment,'p_request':{'sheets':sheets}})
    from .graphs.runner import dispatch_run
    await dispatch_run(run_id)
    return {'runId':run_id}


@router.get("/admin/models", response_model=list[ModelConfigView])
async def get_models(request: Request, response: Response):
    return await dispatch("admin/models", request, response)


@router.get("/admin/model-options", response_model=ModelOptions)
async def get_model_options(request: Request, response: Response):
    return await dispatch("admin/model-options", request, response)


@router.api_route("/{path:path}", methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def dispatch(path: str, request: Request, response: Response):
    method = request.method
    if method != "GET":
        same_origin(request)
    response.headers["Cache-Control"] = "private, no-store"
    parts = path.split("/")
    if path == "auth/login" and method == "POST":
        data = await body(request, 5000)
        result = await db.auth("token?grant_type=password", method="POST", body={"email": text(data, "email", 3, 254), "password": text(data, "password", 1, 256)})
        profile = await db.one("profiles", {"id": f"eq.{result['user']['id']}"}, required=False)
        if profile and not profile["active"] or not profile and not confirmed(result["user"]):
            raise HTTPException(403, "This account is not active.")
        set_session(response, result)
        return {"profile": profile}
    if path == "auth/logout" and method == "POST":
        from .security import ACCESS
        token = request.cookies.get(ACCESS)
        if token:
            try:
                await db.auth("logout", method="POST", token=token)
            except HTTPException:
                pass
        clear_session(response)
        return {"ok": True}
    profile = await require_profile(request, response, admin=path.startswith("admin/"), allow_password=path == "auth/password")
    owner = profile["id"]
    if path == "auth/password" and method == "POST":
        if profile.get("is_public_demo"):
            raise HTTPException(403, "The shared demo account cannot change its password.")
        password = text(await body(request), "password", 12, 128)
        await db.auth("user", method="PUT", token=request.state.access_token, body={"password": password})
        await db.update("profiles", {"must_change_password": False}, id=owner)
        return {"ok": True}
    if path == "projects":
        if method == "GET":
            return await db.rpc("projects_for", {"p_user": owner})
        if method == "POST":
            name = text(await body(request), "name", 1, 100)
            response.status_code = 201
            return (await db.rpc("create_project", {"p_user": owner, "p_name": name}))[0]
    if parts[0] == "projects" and len(parts) >= 2:
        project_id = repo.identifier(parts[1])
        project = await repo.owned_project(project_id, owner)
        if len(parts) == 2 and method == "GET":
            return await repo.workspace(project_id, owner)
        if len(parts) == 2 and method == "DELETE":
            if profile.get("is_public_demo"):
                raise HTTPException(403, "The shared demo account cannot delete projects.")
            return {"ok": True, "filesRemoved": await repo.delete_project(project_id, owner)}
        if len(parts) == 3 and parts[2] == "chat" and method == "POST":
            await refuse_older_engine(profile)
            if os.getenv("VERCEL") == "1" and not os.getenv("SUPABASE_DATABASE_URL"):
                raise HTTPException(503, "LangGraph checkpoint storage is not configured. Add the server-only Supabase transaction-pooler URL.")
            payload = ChatRequest.model_validate(await body(request))
            app_settings = await db.one("app_settings", {"id": "eq.true"})
            if app_settings["settings"]["emergencyStop"]:
                raise HTTPException(423, "New work is paused by the administrator.")
            await models.configuration("coordinator")
            run_id = await db.rpc("submit_run_v3", {"p_project": project_id, "p_owner": owner,
                "p_base": str(payload.baseRevisionId) if payload.baseRevisionId else None,
                "p_message": payload.message, "p_selected": payload.selectedIds,
                "p_key": str(payload.idempotencyKey), "p_environment": settings().environment})
            if os.getenv("FORMA_HARNESS_VERSION", "3") == "4" and not profile.get("is_public_demo"):
                await db.update("runs", {"harness_version": 4,
                    "research_mode": os.getenv("FORMA_RESEARCH_MODE", "true").lower() == "true"}, id=run_id, status="queued")
            from .engine import dispatch_run
            await dispatch_run(run_id)
            response.status_code = 202
            return {"runId": run_id}
        if len(parts) == 3 and parts[2] == "feedback" and method == "POST":
            data = await body(request)
            run_id = data.get("runId")
            if run_id:
                run = await repo.owned_run(run_id, owner)
                if run["project_id"] != project_id:
                    raise HTTPException(404, "Run not found.")
            await db.insert("feedback", {"project_id": project_id, "revision_id": project["current_revision_id"], "run_id": run_id, "owner_id": owner, "content": text(data, "content", 1, 4000)})
            return {"ok": True}
    if parts[0] == "runs" and len(parts) >= 2:
        run = await repo.owned_run(parts[1], owner)
        if len(parts) == 2 and method == "GET":
            return run
        if len(parts) == 3 and method == "POST":
            if parts[2] != "cancel":
                await refuse_older_engine(profile)
            if run.get("backend_version") != 3 or run.get("execution_environment") != settings().environment:
                raise HTTPException(409, "This run belongs to another runtime. Start a new request here.")
            if profile.get("is_public_demo") and parts[2] in ("continue", "resume"):
                demo_messages = await db.rest("messages", params={"run_id": f"eq.{run['id']}",
                    "role": "eq.user", "select": "id", "limit": "4"})
                if len(demo_messages) >= 4:
                    raise HTTPException(429, "This demo run has reached its follow-up limit. Start a new design later.")
            if parts[2] == "cancel":
                if run.get('harness_version', 3) >= 4:
                    changed = await db.rpc('cancel_research_run', {
                        'p_run': run['id'], 'p_owner': owner})
                else:
                    changed = bool(await db.rest("runs", "PATCH", params={
                        "id": f"eq.{run['id']}",
                        "status": "in.(queued,running,paused,waiting_input)"}, body={
                        "status": "cancelled", "updated_at": repo.utcnow()}))
                from .engine import cancel_run
                if changed:
                    await cancel_run(run["id"])
                return {"ok": True}
            if parts[2] == "wake":
                if profile["role"] != "admin":
                    raise HTTPException(403, "Administrator access required for scheduler recovery.")
                from .workflow_recovery import wake_queued_run
                return await wake_queued_run(run)
            if parts[2] == "continue":
                if run["status"] not in ("waiting_input", "paused"):
                    raise HTTPException(409, "This run is not waiting for input.")
                from .services.runs import resume
                from .graphs.runner import dispatch_run
                if run.get("harness_version", 3) < 4:
                    from .engine import authorize_ambiguous_retry
                    await authorize_ambiguous_retry(run["id"])
                await resume(run["id"], owner, {'kind':'continue'})
                await dispatch_run(run["id"], {"kind": "continue"})
                return {"runId": run["id"]}
            if parts[2] == "resume":
                payload = ResumeRequest.model_validate(await body(request, 13000))
                if run["status"] not in ("waiting_input", "paused"):
                    raise HTTPException(409, "This run is not waiting for input.")
                from .services.runs import resume
                from .graphs.runner import dispatch_run
                value = payload.model_dump()
                if payload.kind == "continue" and run.get("harness_version", 3) < 4:
                    from .engine import authorize_ambiguous_retry
                    await authorize_ambiguous_retry(run["id"])
                message = payload.message or ({"approval": "Approved engineering proposal.",
                    "rejection": "Rejected engineering proposal.", "continue": "Continue."}.get(payload.kind))
                value["message"] = message
                if message and run.get("harness_version", 3) < 4:
                    # Keep the original request and each clarification as
                    # separate chat turns. The deterministic ID makes a
                    # repeated HTTP submission for this paused state safe.
                    from uuid import NAMESPACE_URL, uuid5
                    message_id = str(uuid5(NAMESPACE_URL,
                        f"{run['id']}:{run['updated_at']}:{payload.kind}:{message}"))
                    await db.insert("messages", {"id": message_id,
                        "project_id": run["project_id"], "run_id": run["id"],
                        "role": "user", "content": message}, conflict="id")
                await resume(run["id"], owner, value)
                await dispatch_run(run["id"], value)
                return {"runId": run["id"]}
    if parts[0] == "artifacts" and len(parts) == 2 and method == "GET":
        return await repo.signed_artifact(parts[1], owner)
    if path == "admin/settings":
        if method == "GET":
            return (await db.one("app_settings", {"id": "eq.true"}))["settings"]
        if method == "POST":
            value = AppSettings.model_validate(await body(request)).model_dump()
            await db.update("app_settings", {"settings": value}, id="true")
            return {"ok": True}
    if path == "admin/model-options" and method == "GET":
        rows = await models.catalog()
        eligible = rows
        return {"freeOnly": settings().free_only, "syntheticNemotronTesting": settings().nemotron_testing,
                "models": sorted([{"id": m["id"], "name": m.get("name", m["id"]), "contextLength": m.get("context_length", 0)} for m in eligible], key=lambda x: x["name"])}
    if path == "admin/usage" and method == "GET":
        return await db.rpc("studio_usage", {"p_days": 30})
    if path == "admin/models":
        if method == "GET":
            fields = 'role,provider,base_url,model_id,max_output_tokens,key_hint,active,version,tested_at,context_length,reasoning_token_reserve,data_collection,qualification,prompt_cache'
            rows = await db.rest("model_configs", params={"select":fields})
            drafts = await db.rest("model_config_candidates", params={"select":fields})
            working = {row["role"]: row for row in rows}
            merged = {**working, **{row["role"]: row for row in drafts}}
            return [{**row, "provider": row.get("provider", "openrouter"), "base_url": row.get("base_url"),
                     "pending": role in {draft["role"] for draft in drafts},
                     "activeConfig": working.get(role)} for role, row in merged.items()]
        if method == "POST":
            data = await body(request, 5000)
            role = data.get("role")
            if role not in ("coordinator", "cad", "engineering"):
                raise HTTPException(400, "Invalid role.")
            model_id = text(data, "modelId", 3, 160)
            provider = data.get("provider", "openrouter")
            if provider not in ("openrouter", "openai_compatible", "anthropic", "openai"):
                raise HTTPException(400, "Unsupported provider.")
            base_url = data.get("baseUrl")
            if base_url is not None and not isinstance(base_url, str):
                raise HTTPException(400, "Invalid base URL.")
            if provider == "openai_compatible" and not (base_url or "").strip():
                raise HTTPException(400, "A base URL is required for an OpenAI-compatible provider.")
            if provider != "openrouter" and (base_url or "").strip():
                try:
                    base_url = compatible_base_url({"base_url": base_url})
                except models.ModelFailure as exc:
                    raise HTTPException(400, str(exc)) from None
            else:
                base_url = None
            max_output_tokens = data.get("maxTokens")
            if max_output_tokens is not None:
                if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or not 16 <= max_output_tokens <= 131072:
                    raise HTTPException(400, "Max output tokens must be an integer between 16 and 131072.")
            active = await db.one("model_configs", {"role": f"eq.{role}"}, required=False)
            candidate = await db.one("model_config_candidates", {"role": f"eq.{role}"}, required=False)
            # A saved key belongs to one service. Never send it to another address.
            same = lambda row: row and row.get("provider", "openrouter") == provider and (  # noqa: E731
                urlsplit(row.get("base_url") or "").netloc == urlsplit(base_url or "").netloc)
            old = candidate if same(candidate) else active if same(active) else None
            new_key = "Enter an API key for this connection." if candidate or active else "Enter an API key for the first connection."
            api_keys = data.get("apiKeys")
            if api_keys is not None:
                if not isinstance(api_keys, list):
                    raise HTTPException(400, "API keys must be a list.")
                if any(not isinstance(item, str) for item in api_keys):
                    raise HTTPException(400, "Each API key must be text.")
                api_keys = [item.strip() for item in api_keys if item.strip()]
                if len(api_keys) > 3 or any(not 10 <= len(item) <= 512 for item in api_keys):
                    raise HTTPException(400, "Enter between one and three API keys, each 10 to 512 characters.")
                if len(set(api_keys)) != len(api_keys):
                    raise HTTPException(400, "API keys must be unique and listed in fallback order.")
                if data.get("apiKey") and api_keys:
                    raise HTTPException(400, "Send apiKey or apiKeys, not both.")
                if len(api_keys) > 1 and (provider != "openai_compatible"
                        or urlsplit(base_url or "").hostname != "generativelanguage.googleapis.com"):
                    raise HTTPException(400, "Ordered key fallback is currently supported only for Google AI Studio Gemini.")
                if api_keys:
                    encrypted, hint = encrypt_secret_set(api_keys, role), "••••" + api_keys[0][-4:]
                elif old:
                    encrypted, hint = old["encrypted_key"], old["key_hint"]
                elif is_private_endpoint(base_url or ""):
                    encrypted, hint = encrypt_secret("not-needed", role), "no key"
                else:
                    raise HTTPException(400, new_key)
            elif data.get("apiKey"):
                key = text(data, "apiKey", 10, 512)
                encrypted, hint = encrypt_secret(key, role), "••••" + key[-4:]
            elif old:
                encrypted, hint = old["encrypted_key"], old["key_hint"]
            elif is_private_endpoint(base_url or ""):
                # Ollama, vLLM and similar servers on your own network often have no key.
                encrypted, hint = encrypt_secret("not-needed", role), "no key"
            else:
                raise HTTPException(400, new_key)
            context_length = data.get('contextLength')
            reserve = data.get('reasoningTokenReserve',0)
            if context_length is not None and (isinstance(context_length,bool) or not isinstance(context_length,int) or context_length<4096):
                raise HTTPException(400,'Context length must be an integer of at least 4096 tokens.')
            if isinstance(reserve,bool) or not isinstance(reserve,int) or reserve<0:
                raise HTTPException(400,'Reasoning reservation must be a nonnegative integer.')
            policy = data.get('dataCollection','deny')
            if policy not in {'deny','allow'}:
                raise HTTPException(400,'Invalid provider data collection policy.')
            if data.get('promptCache', 'auto') not in {'auto', 'off'}:
                raise HTTPException(400, 'Prompt caching must be auto or off.')
            if context_length is None and provider != 'openrouter':
                context_length = await models.known_context(provider, base_url, model_id, decrypt_secret_set(encrypted, role)[0])
            try:
                validate_candidate({"provider": provider, "base_url": base_url,
                                    "model_id": model_id, "context_length": context_length})
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            await db.rpc('stage_model_candidate',{'p_role':role,
                'p_expected_version':max((active or {}).get('version',0),(candidate or {}).get('version',0)),
                'p_config':{"provider": provider, "base_url": base_url,
                "model_id": model_id, "max_output_tokens": max_output_tokens,
                "encrypted_key": encrypted, "key_hint": hint,
                'context_length':context_length,'reasoning_token_reserve':reserve,'data_collection':policy,
                'prompt_cache': data.get('promptCache', 'auto')}})
            return {"ok": True}
    if parts[:2] == ["admin", "models"] and len(parts) >= 3:
        role = parts[2]
        if role not in ("coordinator", "cad", "engineering"):
            raise HTTPException(400, "Invalid role.")
        if len(parts) == 3 and method == "DELETE":
            await db.rest("model_config_candidates", "DELETE", params={"role": f"eq.{role}"})
            await db.rest("model_configs", "DELETE", params={"role": f"eq.{role}"})
            return {"ok": True}
        if len(parts) == 4 and method == "POST":
            if parts[3] == "test":
                return await models.test_connection(role)
            if parts[3] == "activate":
                row = await db.one("model_config_candidates", {"role": f"eq.{role}"})
                if not row["tested_at"]:
                    raise HTTPException(409, "Test this configuration before activating it.")
                updated = await db.rpc("activate_model_candidate", {"p_role": role, "p_version": row["version"]})
                if not updated:
                    raise HTTPException(409, "The configuration changed. Test the current version.")
                return {"ok": True}
    if path == "admin/users":
        if method == "GET":
            return await db.rest("profiles", params={"order": "created_at.desc"})
        if method == "POST":
            data = await body(request, 5000)
            email, name, password = text(data, "email", 3, 254), text(data, "name", 1, 80), text(data, "password", 12, 128)
            result = await db.auth("admin/users", method="POST", admin=True, body={"email": email, "password": password, "email_confirm": True})
            user_id = result.get("id", (result.get("user") or {}).get("id"))
            try:
                await db.insert("profiles", {"id": user_id, "email": email, "display_name": name, "must_change_password": True})
                # The administrator made this account, so it gets a workspace without limits. Plans can change that later.
                workspace = await db.rpc("workspace_of", {"p_user": user_id})
                await db.update("workspaces", {"plan": "internal"}, id=workspace)
            except Exception:
                await db.auth(f"admin/users/{user_id}", method="DELETE", admin=True)
                raise
            response.status_code = 201
            return {"ok": True}
    if parts[:2] == ["admin", "users"] and len(parts) == 3 and method == "POST":
        user_id = repo.identifier(parts[2])
        if user_id == owner:
            raise HTTPException(400, "Use your account settings to change your own password.")
        data = await body(request, 5000)
        if "password" in data:
            await db.auth(f"admin/users/{user_id}", method="PUT", admin=True, body={"password": text(data, "password", 12, 128)})
            await db.update("profiles", {"must_change_password": True}, id=user_id)
        if "active" in data:
            if not isinstance(data["active"], bool):
                raise HTTPException(400, "Invalid account status.")
            await db.update("profiles", {"active": data["active"]}, id=user_id)
        return {"ok": True}
    if path == "admin/tracing" and method == "GET":
        from .tracing import status
        return await status()
    if path == "admin/tracing/test" and method == "POST":
        from .tracing import connection_test
        return await connection_test()
    if path == "admin/checkpoints/setup" and method == "POST":
        from .services.checkpoints import setup_and_harden
        await setup_and_harden()
        return {"ok": True}
    if parts[0] == "runs" and len(parts) == 3 and parts[2] == "trace" and method == "GET":
        run = await repo.owned_run(parts[1], owner)
        if profile["role"] != "admin":
            raise HTTPException(403, "Administrator access required for private traces.")
        from .tracing import trace_link
        return await trace_link(run["id"])
    raise HTTPException(404, "Endpoint not found.")
