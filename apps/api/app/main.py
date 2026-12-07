from fastapi import FastAPI

from app.api import admin, anniversaries, auth, devices, expenses, health, households, live_activity, me, people, schedules
from app.core.config import settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.ratelimit import RateLimitMiddleware


def create_app() -> FastAPI:
    configure_logging(settings.env)
    app = FastAPI(title="Gia Đình API")
    install_error_handlers(app)
    app.add_middleware(RateLimitMiddleware)
    app.include_router(health.router)
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(me.router, prefix="/api/v1")
    app.include_router(households.router, prefix="/api/v1")
    app.include_router(people.router, prefix="/api/v1")
    app.include_router(anniversaries.router, prefix="/api/v1")
    app.include_router(schedules.router, prefix="/api/v1")
    app.include_router(devices.router, prefix="/api/v1")
    app.include_router(live_activity.router, prefix="/api/v1")
    app.include_router(expenses.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    return app


app = create_app()
