from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import service, v08, workflow
from .workflow_schemas import WorkflowAction, WorkflowResponse
from .schemas import (
    Chat, ChatCreate, ChatResponse, ChatType, ContextPatch, ContextResponse, Message, MessageRequest, MessageResponse, Page,
)


router = APIRouter(prefix="/chats", tags=["chats"], responses={code: {"model": ErrorResponse} for code in (401, 404, 422)})
Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(max_length=512)]


@router.post("", status_code=201, operation_id="createChat", response_model_exclude_none=True)
def create_chat(body: ChatCreate, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[ChatResponse]:
    response.headers["Cache-Control"] = "no-store"
    adapter = v08 if uses_v08(db) else service
    return SuccessResponse(data=ChatResponse(chat=adapter.create_chat(db, user.user_id, body)), meta=response_meta(request))


@router.get("", operation_id="listChats", response_model_exclude_none=True, responses={400: {"model": ErrorResponse}})
def list_chats(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
               chat_type: ChatType | None = None, cursor: Cursor = None, limit: Limit = 20) -> SuccessResponse[Page[Chat]]:
    response.headers["Cache-Control"] = "no-store"
    adapter = v08 if uses_v08(db) else service
    data = adapter.list_chats(db, user.user_id, chat_type, limit, cursor, request.app.state.settings.jwt_secret)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post(
    "/{chat_id}/messages",
    operation_id="sendChatMessage",
    response_model_exclude_none=True,
    responses={
        code: {"model": ErrorResponse}
        for code in (
            409,
            429,
            502,
            503,
            504,
        )
    },
)
def send_message(
    chat_id: UUID,
    body: MessageRequest,
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[MessageResponse]:

    response.headers["Cache-Control"] = "no-store"

    provider = getattr(
        request.app.state,
        "recommendation_model_provider",
        None,
    )

    data = service.send_message(
        db,
        user.user_id,
        chat_id,
        body,
        request.app.state.settings.jwt_secret,
        request.app.state.chat_message_limiter,
        provider=provider,
        assistant_provider=getattr(
            request.app.state,
            "assistant_model_provider",
            None,
        ),
        request_id=request.state.request_id,
        assistant_registry_json=(
            request.app.state.settings.assistant_source_registry
        ),
        assistant_policy_registry_json=(
            request.app.state.settings.assistant_policy_source_registry
        ),
        require_model=(
            request.app.state.settings.recommendation_chat_mode
            == "MODEL"
        ),
        commute_provider=getattr(
            request.app.state,
            "market_commute_provider",
            None,
        ),
        market_min_samples=getattr(
            request.app.state,
            "market_comparison_min_samples",
            None,
        ),
    )
    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )


@router.get("/{chat_id}/messages", operation_id="listChatMessages", response_model_exclude_none=True,
            responses={400: {"model": ErrorResponse}})
def list_messages(chat_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                  cursor: Cursor = None, limit: Limit = 20) -> SuccessResponse[Page[Message]]:
    response.headers["Cache-Control"] = "no-store"
    adapter = v08 if uses_v08(db) else service
    data = adapter.list_messages(db, user.user_id, chat_id, limit, cursor, request.app.state.settings.jwt_secret)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.delete("/{chat_id}", status_code=204, operation_id="deleteChat", response_class=Response)
def delete_chat(chat_id: UUID, db: DatabaseSession, user: CurrentUser) -> Response:
    adapter = v08 if uses_v08(db) else service
    adapter.delete_chat(db, user.user_id, chat_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/{chat_id}/context", operation_id="getChatContext", response_model_exclude_none=True)
def get_context(chat_id: UUID, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[ContextResponse]:
    response.headers["Cache-Control"] = "no-store"
    adapter = v08 if uses_v08(db) else service
    data = ContextResponse(context=adapter.get_context(db, user.user_id, chat_id))
    return SuccessResponse(data=data, meta=response_meta(request))


@router.patch("/{chat_id}/context", operation_id="updateChatContext", response_model_exclude_none=True,
              responses={409: {"model": ErrorResponse}})
def update_context(chat_id: UUID, body: ContextPatch, request: Request, response: Response, db: DatabaseSession,
                   user: CurrentUser) -> SuccessResponse[ContextResponse]:
    response.headers["Cache-Control"] = "no-store"
    adapter = v08 if uses_v08(db) else service
    data = ContextResponse(context=adapter.update_context(db, user.user_id, chat_id, body))
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/{chat_id}/recommendation-workflow", operation_id="getRecommendationWorkflow",
            response_model_exclude_none=True)
def get_recommendation_workflow(chat_id: UUID, request: Request, response: Response, db: DatabaseSession,
                                user: CurrentUser) -> SuccessResponse[WorkflowResponse]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=workflow.get_workflow(db, user.user_id, chat_id), meta=response_meta(request))


@router.post("/{chat_id}/recommendation-workflow/actions", operation_id="applyRecommendationWorkflowAction",
             response_model_exclude_none=True, responses={code: {"model": ErrorResponse} for code in (409, 502, 503, 504)})
def apply_recommendation_workflow_action(chat_id: UUID, body: WorkflowAction, request: Request, response: Response,
                                         db: DatabaseSession, user: CurrentUser) -> SuccessResponse[WorkflowResponse]:
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    data = workflow.apply_action(db, user.user_id, chat_id, body,
                                 classifier=getattr(state, "recommendation_v3_classifier", None),
                                 commute_provider=(getattr(state, "recommendation_spatial_provider", None)
                                                   or getattr(state, "market_commute_provider", None)),
                                 min_samples=getattr(state, "market_comparison_min_samples", None))
    return SuccessResponse(data=data, meta=response_meta(request))
