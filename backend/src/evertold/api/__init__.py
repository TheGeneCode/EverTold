from fastapi import APIRouter

from evertold.api.about import router as about_router
from evertold.api.admin import router as admin_router
from evertold.api.attachments import router as attachments_router
from evertold.api.auth import router as auth_router
from evertold.api.entries import router as entries_router
from evertold.api.export import router as export_router
from evertold.api.facts import router as facts_router
from evertold.api.features import router as features_router
from evertold.api.health import router as health_router
from evertold.api.imports import router as imports_router
from evertold.api.journals import router as journals_router
from evertold.api.me import router as me_router
from evertold.api.prompts import router as prompts_router
from evertold.api.reactions import router as reactions_router
from evertold.api.search import router as search_router
from evertold.api.sync import router as sync_router
from evertold.api.transcriber import router as transcriber_router
from evertold.api.unsubscribe import router as unsubscribe_router
from evertold.api.viewer import router as viewer_router

api_router = APIRouter(prefix="/api")
api_router.include_router(health_router)
api_router.include_router(about_router)
api_router.include_router(auth_router)
api_router.include_router(me_router)
api_router.include_router(features_router)
api_router.include_router(unsubscribe_router)
api_router.include_router(admin_router)
api_router.include_router(imports_router)
api_router.include_router(journals_router)
api_router.include_router(prompts_router)
api_router.include_router(viewer_router)
api_router.include_router(facts_router)
api_router.include_router(entries_router)
api_router.include_router(attachments_router)
api_router.include_router(reactions_router)
api_router.include_router(sync_router)
api_router.include_router(search_router)
api_router.include_router(export_router)
api_router.include_router(transcriber_router)

# Dev-only mailbox route is registered per-app in main.py::create_app rather than here:
# `evertold.api` is imported once per process (module caching), so a module-level check of
# `get_settings().dev_mailbox_api` would only ever see the value from the first import and
# never react to a later test flipping the env var.
