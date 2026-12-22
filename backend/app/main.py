import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.exceptions import install_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.getLogger("twiggy").setLevel(settings.log_level)
    app = FastAPI(title="Twiggy Genie")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_handlers(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app_name": app.title, "environment": settings.app_env}

    return app


app = create_app()
