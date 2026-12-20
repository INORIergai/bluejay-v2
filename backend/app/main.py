from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from app.security.api_policy import install_response_filters, module_policy
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session

from app.api import (
    agents,
    app_updates,
    auth,
    channels,
    chat,
    evolution,
    feedback,
    general_skills,
    knowledge,
    knowledge_bases,
    memories,
    mock,
    model_configs,
    mcp_oauth,
    persona,
    scheduled_tasks,
    sessions,
    skills,
    teams,
    tools,
    traces,
    ui_config,
    wechat_kf,
)
from app.async_jobs import shutdown_async_jobs, start_async_jobs
from app.a2a import recover_codex_a2a_tasks, router as a2a_router, stop_codex_a2a_tasks
from app.channels import start_channel_services, stop_channel_services
from app.config import get_settings
from app.collaboration.api import router as collaboration_router
from app.collaboration.jobs import recover as recover_collaborations
from app.core.harness_recovery import (
    recover_orphan_harness_runs,
    start_harness_recovery_sweeper,
    stop_harness_recovery_sweeper,
)
from app.db import engine, init_db
from app.public_api import create_public_api_app
from app.public_api.jobs import cleanup_public_api_records, recover_public_jobs
from app.public_api.maintenance import start_public_api_maintenance, stop_public_api_maintenance
from app.public_api.webhooks import enqueue_due_webhook_deliveries
from app.runtime_lock import acquire_runtime_instance_lock, release_runtime_instance_lock
from app.scheduled_tasks.worker import start_background_worker, stop_background_worker
from app.tools.a2a_recovery import recover_a2a_client_tasks
from app.teams.sweeper import start_timeout_sweeper, stop_timeout_sweeper
from app.version import app_version

logger = logging.getLogger(__name__)

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=app_version(),
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
from staffdeck_harness.runtime.management import ModuleManagementMiddleware
app.add_middleware(ModuleManagementMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    acquire_runtime_instance_lock()
    try:
        from staffdeck_harness.distribution.runtime_bundle import ensure_runtime_archive
        ensure_runtime_archive()
        start_async_jobs()
        init_db()
        from staffdeck_harness.distribution.bootstrap import initialize_defaults
        with Session(engine) as db:
            initialize_defaults(db)
        import os
        os.environ.pop("STAFFDECK_INITIAL_ADMIN_PASSWORD", None)
        from staffdeck_harness.runtime import start_harness_runtime

        # Assemble the deployment PEP before background workers admit work.
        start_harness_runtime(settings)
        watch_skills(app)
        from staffdeck_harness.runtime.services import recover_runtime_runs
        recover_runtime_runs(startup=True)
        from staffdeck_harness.runtime.services import maintenance_sessions
        for db in maintenance_sessions():
            recover_collaborations(db)
        recover_codex_a2a_tasks()
        recover_a2a_client_tasks()
        start_background_worker()
        start_channel_services()
        start_timeout_sweeper()
        start_harness_recovery_sweeper()
        from app.tools.external_task_worker import start_external_task_worker
        start_external_task_worker()
        # Internal durable jobs (for example feedback analysis) use the same
        # recovery table even when the externally exposed API is disabled.
        recover_public_jobs()
        if settings.public_api_enabled:
            cleanup_public_api_records()
            enqueue_due_webhook_deliveries()
            start_public_api_maintenance()
    except Exception:
        release_runtime_instance_lock()
        raise


@app.on_event("shutdown")
def on_shutdown() -> None:
    if hasattr(app.state, "bluejay_stop"):
        app.state.bluejay_stop.set()
    try:
        stop_codex_a2a_tasks()
        stop_public_api_maintenance()
        stop_channel_services()
        stop_background_worker()
        stop_timeout_sweeper()
        stop_harness_recovery_sweeper()
        from app.tools.external_task_worker import stop_external_task_worker
        stop_external_task_worker()
        shutdown_async_jobs()
        if settings.harness_v3_enabled or settings.harness_admin_api_enabled:
            from staffdeck_harness.runtime import stop_harness_runtime
            stop_harness_runtime()
    finally:
        release_runtime_instance_lock()


@app.get("/api/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok", "app": "StaffDeck"}


from app.bluejay import router as bluejay_router, watch_skills
from app.bluejay_work import router as work_router
from app.bluejay_governance import router as governance_router
from app.bluejay_oidc import router as oidc_router
from app.bluejay_desktop import router as desktop_router
app.include_router(desktop_router)
app.include_router(oidc_router)
app.include_router(governance_router)
app.include_router(work_router)
app.include_router(collaboration_router)
from app.bluejay_catalog import router as catalog_router
app.include_router(catalog_router)
app.include_router(bluejay_router)
app.include_router(app_updates.router)
from staffdeck_harness.product_features import FRAMEWORK_MANAGEMENT_INCLUDED
if FRAMEWORK_MANAGEMENT_INCLUDED and settings.harness_admin_api_enabled:
    from staffdeck_harness.distribution.api import router as packages_router, builders as package_builders_router
    app.include_router(packages_router)
    app.include_router(package_builders_router)
from app.api.external_business_tasks import enterprise_router as external_task_router, callback_router as external_callback_router
app.include_router(external_task_router)
app.include_router(external_callback_router)
app.include_router(chat.router)
app.include_router(agents.chat_router)
app.include_router(ui_config.chat_router)
app.include_router(auth.router)
app.include_router(agents.scope_router)
app.include_router(agents.enterprise_router, dependencies=[Depends(module_policy("agent"))])
app.include_router(general_skills.router, dependencies=[Depends(module_policy("general_skill"))])
app.include_router(knowledge_bases.router, dependencies=[Depends(module_policy("knowledge_base"))])
app.include_router(knowledge.router, dependencies=[Depends(module_policy("knowledge_base", use_endpoints=("search_knowledge",)))])
app.include_router(skills.router, dependencies=[Depends(module_policy("sop"))])
app.include_router(model_configs.router, dependencies=[Depends(module_policy("model_config"))])
app.include_router(memories.router)
app.include_router(evolution.router)
app.include_router(feedback.router)
app.include_router(persona.router)
app.include_router(scheduled_tasks.enterprise_router)
app.include_router(scheduled_tasks.chat_router)
app.include_router(scheduled_tasks.chat_draft_router)
app.include_router(ui_config.enterprise_router)
app.include_router(channels.router)
from app.channels.execution_scope import router as channel_scope_router
app.include_router(channel_scope_router)
app.include_router(wechat_kf.router)
app.include_router(teams.router, dependencies=[Depends(module_policy("team", use_endpoints=("tl_chat_endpoint", "create_team_task_endpoint")))])
app.include_router(teams.threads_router)
app.include_router(tools.router, dependencies=[Depends(module_policy("tool", use_endpoints=("test_tool", "probe_tool")))])
app.include_router(mcp_oauth.callback_router)
app.include_router(mcp_oauth.router)
app.include_router(tools.mcp_router, dependencies=[Depends(module_policy("mcp_server"))])
app.include_router(sessions.router)
app.include_router(traces.router)
app.include_router(mock.router)
app.include_router(a2a_router)

# Business frontend compatibility layer (transparent to releases/direct clients).
from app.api_enterprise import register_business_compat

register_business_compat(app)
if FRAMEWORK_MANAGEMENT_INCLUDED and settings.harness_admin_api_enabled:
    try:
        from staffdeck_harness.runtime import mount_admin_api
    except ImportError:
        if settings.harness_v3_enabled:
            raise
    else:
        mount_admin_api(app)

if settings.public_api_enabled:
    app.mount("/api/v1", create_public_api_app())

install_response_filters(app)
