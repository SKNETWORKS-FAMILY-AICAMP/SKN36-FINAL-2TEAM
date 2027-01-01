
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from threading import Lock

import httpx

from anyio import Lock as AsyncLock
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from .api.errors import register_error_handlers
from .api.router import router
from .config import Settings
from .db.session import build_engine

from .integrations.budget_model import BudgetLimitModelClient
from .integrations.recommendation_model import RecommendationModelClient
from .integrations.assistant_model import AssistantModelClient
from .integrations.lifestyle_model import LifestyleModelClient
from .integrations.model_http import ModelHttpClient
from .integrations.recommendation_evaluation import RecommendationEvaluationClient

from .integrations.kakao import KakaoClient
from .integrations.kakao_local import KakaoLocalClient
from .integrations.lifestyle_ai import LifestyleAIClient

from .modules.account.rate_limit import LoginRateLimiter
from .modules.guest.flow import GuestMarketCommuteClient
from .modules.recommendations.shared_spatial import configured_spatial_provider
from .modules.recommendations.data_executor import DevelopmentRecommendationExecutor
from .modules.recommendations.runtime import load_development_profile

def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
) -> FastAPI:

    settings = settings or Settings.from_env()
    development_profile = load_development_profile(settings)

    db_engine = (
        engine
        if engine is not None
        else build_engine(settings.database_url)
    )

    identity_engine = build_engine(settings.database_identity_url) if settings.database_schema_version == "v08" else None
    identity_sessions = sessionmaker(bind=identity_engine, info={"schema_version": "v08"}) if identity_engine else None

    @asynccontextmanager
    async def lifespan(
        app: FastAPI,
    ) -> AsyncGenerator[None, None]:

        try:
            with (
                httpx.Client(timeout=5.0) as client,

                httpx.Client(
                    timeout=settings.model_timeout_seconds,
                    trust_env=False,
                ) as model_client,
            ):

                # 카카오 로그인 API Client
                app.state.kakao = KakaoClient(
                    settings,
                    client,
                )

                # 카카오 주소 및 장소 검색 API Client
                app.state.kakao_local = KakaoLocalClient(
                    client,
                    settings.kakao_local_api_key,
                )

                # 기존 생활 유형 분석 Client
                app.state.lifestyle_ai = LifestyleAIClient(
                    client,
                    settings.openai_api_key,
                    settings.lifestyle_ai_model,
                )

                # 추천 챗봇 모델 Provider
                app.state.recommendation_model_provider = (
                    RecommendationModelClient(
                        model_client,
                        settings.recommendation_model_endpoint,
                        settings.model_service_token,
                        contract_version=settings.recommendation_model_contract_version,
                        timeout_seconds=(
                            settings.model_timeout_seconds
                        ),
                    )
                    if settings.recommendation_chat_mode == "MODEL"
                    else None
                )

                # 도우미 챗봇 모델 Provider
                app.state.assistant_model_provider = (
                    AssistantModelClient(
                        model_client,
                        settings.assistant_model_endpoint,
                        settings.model_service_token,
                        timeout_seconds=(
                            settings.model_timeout_seconds
                        ),
                    )
                    if settings.assistant_model_endpoint
                    else None
                )

                # API-017 가용 예산 계산 Provider
                app.state.budget_limit_provider = (
                    BudgetLimitModelClient(
                        model_client,
                        settings.budget_model_endpoint,
                        settings.model_service_token,
                        timeout_seconds=(
                            settings.model_timeout_seconds
                        ),
                    )
                    if settings.budget_model_endpoint
                    else None
                )

                # API-106 대화 기반 생활 유형 및 가중치 분석 Provider
                app.state.lifestyle_model_provider = (
                    LifestyleModelClient(
                        model_client,
                        settings.lifestyle_classification_endpoint,
                        settings.lifestyle_weight_endpoint,
                        settings.model_service_token,
                        timeout_seconds=(
                            settings.model_timeout_seconds
                        ),
                    )
                    if (
                        settings.lifestyle_classification_endpoint
                        and settings.lifestyle_weight_endpoint
                    )
                    else None
                )

                assistant_model_endpoints = {
                    "guest_recommend_chat": settings.recommendation_model_endpoint,
                    "guest_assist_chat": settings.guest_assist_model_endpoint,
                    "guest_market_commute": settings.guest_market_commute_endpoint,
                    "public_policy_model": settings.public_policy_model_endpoint,
                    "guest_legal_model": settings.guest_legal_model_endpoint,
                    "recommendation_v3_classifier": settings.lifestyle_classification_endpoint,
                    "model_health_live": settings.model_health_live_endpoint,
                    "model_health_ready": settings.model_health_ready_endpoint,
                }
                app.state.guest_lifestyle_model = LifestyleModelClient(
                    model_client, settings.lifestyle_classification_endpoint, "", settings.model_service_token,
                    timeout_seconds=settings.model_timeout_seconds,
                ) if settings.lifestyle_classification_endpoint else None
                for name, endpoint in assistant_model_endpoints.items():
                    setattr(app.state, name, ModelHttpClient(
                        model_client, endpoint, settings.model_service_token,
                        timeout_seconds=(min(settings.model_timeout_seconds, 0.75) if name == "model_health_ready"
                                         else settings.model_timeout_seconds),
                    ) if endpoint else None)
                if app.state.guest_market_commute is not None:
                    app.state.guest_market_commute = GuestMarketCommuteClient(app.state.guest_market_commute)
                app.state.recommendation_spatial_provider = configured_spatial_provider(model_client, settings)
                app.state.market_comparison_min_samples = settings.market_comparison_min_samples

                app.state.guest_recommendation_executor = None
                if development_profile is not None and settings.guest_recommendation_endpoint:
                    app.state.guest_recommendation_executor = DevelopmentRecommendationExecutor(
                        housing_provider=development_profile.housing_provider,
                        ranking_policy=development_profile.ranking_policy,
                        legal_to_admin=development_profile.legal_to_admin,
                        model_provider=RecommendationEvaluationClient(
                            model_client, settings.guest_recommendation_endpoint, settings.model_service_token,
                            mode="LIVE", timeout_seconds=settings.model_timeout_seconds,
                        ),
                    )
                yield

        finally:
            if engine is None:
                db_engine.dispose()
            if identity_engine is not None:
                identity_engine.dispose()

    app = FastAPI(
        title="Escape Home API",
        version="0.1.0",
        lifespan=lifespan,
    )

    # 애플리케이션 설정
    app.state.settings = settings
    app.state.recommendation_development_profile = development_profile
    app.state.readiness_request_lock = AsyncLock()
    app.state.readiness_probe_lock = Lock()

    # 데이터베이스 세션 팩토리
    app.state.session_factory = sessionmaker(
        bind=db_engine, info={"schema_version": settings.database_schema_version, "identity_sessions": identity_sessions},
    )
    app.state.identity_sessions = identity_sessions

    # 로그인 요청 제한
    app.state.login_limiter = LoginRateLimiter(
        settings.login_limit_per_minute
    )

    # 회원 탈퇴 재인증 요청 제한
    app.state.deletion_reauth_limiter = LoginRateLimiter(
        settings.login_limit_per_minute
    )

    # 챗봇 메시지 요청 제한
    app.state.chat_message_limiter = LoginRateLimiter(30)

    # 비회원 API 요청 제한
    app.state.guest_limiter = LoginRateLimiter(30)
    app.state.public_region_limiter = LoginRateLimiter(30)

    # 공통 예외 처리 등록
    register_error_handlers(app)

    # CORS 설정
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(
                settings.allowed_origins
            ),
            allow_credentials=True,
            allow_methods=[
                "POST",
                "GET",
                "PATCH",
                "PUT",
                "DELETE",
            ],
            allow_headers=[
                "Content-Type",
                "Authorization",
                "X-Refresh-Transport",
                "Idempotency-Key",
            ],
        )

    # 전체 API Router 등록
    app.include_router(router)

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.app.main:create_app",
        factory=True,
        reload=True,
    )
