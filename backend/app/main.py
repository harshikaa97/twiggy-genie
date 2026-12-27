import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.accounts import router as accounts_router
from app.api.cart import router as cart_router
from app.api.conversations import router as conversations_router
from app.api.discovery import router as discovery_router
from app.api.orders import router as orders_router
from app.core.config import Settings, get_settings
from app.core.exceptions import install_handlers
from app.core.security import signing_key


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.app_env.strip().lower() not in {"development", "test"}:
        signing_key(settings)
    logging.getLogger("twiggy").setLevel(settings.log_level)
    app = FastAPI(title="Twiggy Genie")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_handlers(app)
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(accounts_router)
    app.include_router(cart_router)
    app.include_router(discovery_router)
    app.include_router(orders_router)
    app.include_router(conversations_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app_name": app.title, "environment": settings.app_env}

    return app


app = create_app()
