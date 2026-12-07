from fastapi import FastAPI

from app.api import health
from app.core.config import settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging(settings.env)
    app = FastAPI(title="Gia Đình API")
    install_error_handlers(app)
    app.include_router(health.router)
    return app


app = create_app()
