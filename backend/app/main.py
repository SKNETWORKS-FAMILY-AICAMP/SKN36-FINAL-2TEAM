from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from .api.errors import register_error_handlers
from .api.router import router
from .config import Settings
from .db.session import build_engine
from .integrations.kakao import KakaoClient
from .integrations.kakao_local import KakaoLocalClient
from .integrations.lifestyle_ai import LifestyleAIClient
from .modules.account.rate_limit import LoginRateLimiter


def create_app(settings: Settings | None = None, *, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db_engine = engine if engine is not None else build_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        try:
            with httpx.Client(timeout=5.0) as client:
                app.state.kakao = KakaoClient(settings, client)
                app.state.kakao_local = KakaoLocalClient(client, settings.kakao_local_api_key)
                app.state.lifestyle_ai = LifestyleAIClient(client, settings.openai_api_key, settings.lifestyle_ai_model)
                yield
        finally:
            if engine is None:
                db_engine.dispose()

    app = FastAPI(title="Escape Home API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = sessionmaker(bind=db_engine)
    app.state.login_limiter = LoginRateLimiter(settings.login_limit_per_minute)
    app.state.deletion_reauth_limiter = LoginRateLimiter(settings.login_limit_per_minute)
    app.state.chat_message_limiter = LoginRateLimiter(30)
    app.state.guest_limiter = LoginRateLimiter(30)
    register_error_handlers(app)
    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins),
                           allow_credentials=True, allow_methods=["POST", "GET", "PATCH", "PUT", "DELETE"],
                           allow_headers=["Content-Type", "Authorization", "X-Refresh-Transport", "Idempotency-Key"])
    app.include_router(router)
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app.main:create_app", factory=True, reload=True)
