import logging

from fastapi import FastAPI

from evertold import __version__
from evertold.api import api_router

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    app = FastAPI(title="Evertold", version=__version__)
    app.include_router(api_router)
    logger.info("Evertold app created (version=%s)", __version__)
    return app


app = create_app()
