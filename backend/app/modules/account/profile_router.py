from fastapi import APIRouter, Request, Response

from ...api.dependencies import BearerIdentity, CurrentUser, DatabaseSession, IdentitySession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import deletion, kakao_auth, service, v08
from .refresh_cookie import clear_refresh_cookie
from .schemas import (
    DeletionAccepted, DeletionReauthResponse, DeletionRequest, KakaoCode, KakaoStart, KakaoStartResponse,
    ProfileUpdate, UserResponse,
)

from ..designs.lifestyle_schemas import (
    LatestWeightsResponse,
)

from ..designs.weight_history import (
    get_latest_weights,
)

router = APIRouter(
    prefix="/users",
    tags=["account"],
    responses={code: {"model": ErrorResponse} for code in (401, 422, 503)},
)


@router.get("/me", operation_id="getCurrentUser")
def get_current_user(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[UserResponse]:
    response.headers["Cache-Control"] = "no-store"
    data = user if uses_v08(db) else service.get_profile(db, user)
    return SuccessResponse(data=UserResponse(user=data), meta=response_meta(request))


@router.patch("/me", operation_id="updateCurrentUser")
def update_current_user(
    body: ProfileUpdate, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[UserResponse]:
    response.headers["Cache-Control"] = "no-store"
    data = v08.update_profile(db, user.user_id, body) if uses_v08(db) else service.update_profile(db, user, body)
    return SuccessResponse(data=UserResponse(user=data), meta=response_meta(request))


@router.post("/me/deletion-reauth/start", operation_id="startDeletionReauthentication", responses={429: {"model": ErrorResponse}})
def start_deletion_reauthentication(
    body: KakaoStart, request: Request, response: Response, db: DatabaseSession,
    user: CurrentUser, identity: BearerIdentity, identity_db: IdentitySession,
) -> SuccessResponse[KakaoStartResponse]:
    if not request.app.state.deletion_reauth_limiter.allow(str(user.user_id)):
        raise ApiError(429, "RATE_LIMITED", "본인 확인 요청이 많습니다. 잠시 후 다시 시도해 주세요.")
    data = (v08.begin_flow(identity_db, request.app.state.kakao, body.redirect_uri, user.user_id, identity.session_id)
            if uses_v08(db) else
            kakao_auth.begin_flow(db, request.app.state.kakao, body.redirect_uri, user.user_id, identity.session_id))
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/me/deletion-reauth", operation_id="reauthenticateForDeletion",
             responses={403: {"model": ErrorResponse}, 502: {"model": ErrorResponse}})
def reauthenticate_for_deletion(
    body: KakaoCode, request: Request, response: Response, db: DatabaseSession,
    user: CurrentUser, identity: BearerIdentity, identity_db: IdentitySession,
) -> SuccessResponse[DeletionReauthResponse]:
    if uses_v08(db):
        token = v08.reauthenticate_for_deletion(identity_db, request.app.state.kakao, body, user.user_id,
                                                 identity.session_id)
    else:
        provider = kakao_auth.exchange_code(db, request.app.state.kakao, body, identity.user_id, identity.session_id)
        token = deletion.authorize_deletion(db, identity.user_id, identity.session_id, provider.kakao_id)
    response.headers["Cache-Control"] = "no-store"
    data = DeletionReauthResponse(reauth_token=token, expires_in=deletion.REAUTH_TTL_SECONDS)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.delete("/me", status_code=202, operation_id="deleteCurrentUser")
def delete_current_user(
    body: DeletionRequest, request: Request, response: Response, db: DatabaseSession,
    user: CurrentUser, identity: BearerIdentity, identity_db: IdentitySession,
) -> SuccessResponse[DeletionAccepted]:
    if not body.confirmation:
        raise ApiError(422, "INVALID_INPUT", "회원 탈퇴에 동의해 주세요.")
    if uses_v08(db):
        v08.request_deletion(db, identity_db, request.app.state.settings, user.user_id, identity.session_id,
                             body.reauth_token.get_secret_value())
    else:
        deletion.request_deletion(db, user.user_id, identity.session_id, body.reauth_token.get_secret_value())
    clear_refresh_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=DeletionAccepted(), meta=response_meta(request))

@router.get(
    "/me/weights/latest",
    operation_id="getLatestWeights",
)
def get_current_user_latest_weights(
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[LatestWeightsResponse]:

    data = get_latest_weights(
        db,
        user.user_id,
    )

    response.headers["Cache-Control"] = "no-store"

    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )
