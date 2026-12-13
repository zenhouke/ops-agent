from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlmodel import Session

from app.api.schemas import (
    ConversationAppendEventsRequest,
    ConversationAppendEventsResponse,
    ConversationAssetScopeUpdateRequest,
    ConversationRewriteRequest,
    ConversationRewriteResponse,
    ConversationContextStatusView,
    ConversationEventsPageView,
    ConversationTokenUsageView,
    ConversationCreateRequest,
    ConversationCreateResponse,
    ConversationDetailView,
    ConversationSummaryView,
)
from app.db.repositories.model_usage import latest_agent_usage, sum_conversation_usage
from app.db.session import engine, get_session
from app.services.asset_service import get_asset_record
from app.services.context_manager import ContextManager, JsonObject
from app.services.conversation_factory import get_conversation_service
from app.services.model_service import ModelService

router = APIRouter()


@router.get("/api/conversations", response_model=list[ConversationSummaryView])
def list_conversations() -> list[ConversationSummaryView]:
    service = get_conversation_service()
    return [ConversationSummaryView.model_validate(summary.__dict__) for summary in service.list_conversations()]


@router.post("/api/conversations", response_model=ConversationCreateResponse)
def create_conversation(
    payload: ConversationCreateRequest,
    session: Session = Depends(get_session),
) -> ConversationCreateResponse:
    if payload.allowed_asset_ids:
        asset_id_set: set[int] = {int(candidate) for candidate in payload.allowed_asset_ids}
        if payload.asset_id is not None:
            asset_id_set.add(int(payload.asset_id))
        allowed_asset_ids: list[int] = sorted(asset_id_set)
        asset_id: int | None = int(payload.asset_id) if payload.asset_id is not None else allowed_asset_ids[0]
        scope_mode = "single" if len(allowed_asset_ids) == 1 else "multi"
    elif payload.asset_id is None:
        allowed_asset_ids = []
        asset_id = None
        scope_mode = "multi"
    else:
        allowed_asset_ids = [int(payload.asset_id)]
        asset_id = int(payload.asset_id)
        scope_mode = "single"
    missing_asset_ids = [
        candidate_id
        for candidate_id in allowed_asset_ids
        if candidate_id != 0 and get_asset_record(session, candidate_id) is None
    ]
    if missing_asset_ids:
        raise HTTPException(
            status_code=404,
            detail=f"Assets not found: {', '.join(str(candidate_id) for candidate_id in missing_asset_ids)}",
        )
    service = get_conversation_service()
    from app.composition import get_console_app_service
    runtime_manager = get_console_app_service().runtime_manager
    summary = service.create_conversation(
        selected_model=payload.selected_model,
        asset_id=asset_id,
        scope_mode=scope_mode,
        allowed_asset_ids=allowed_asset_ids,
        can_reuse=lambda conversation_id: not runtime_manager.list_runtimes(conversation_id),
    )
    return ConversationCreateResponse(
        conversation=ConversationSummaryView.model_validate(summary.__dict__),
        events=[],
    )


@router.patch("/api/conversations/{conversation_id}/assets", response_model=ConversationSummaryView)
def update_conversation_assets(
    conversation_id: str,
    payload: ConversationAssetScopeUpdateRequest,
    session: Session = Depends(get_session),
) -> ConversationSummaryView:
    from app.composition import get_console_app_service

    active_runtimes = [
        runtime
        for runtime in get_console_app_service().runtime_manager.list_runtimes(conversation_id)
        if not runtime.state.is_terminal()
    ]
    if active_runtimes:
        raise HTTPException(
            status_code=409,
            detail="Cannot change conversation asset scope while an agent run is active.",
        )
    normalized_ids = sorted({int(candidate_id) for candidate_id in payload.allowed_asset_ids})
    missing_asset_ids = [
        candidate_id
        for candidate_id in normalized_ids
        if candidate_id != 0 and get_asset_record(session, candidate_id) is None
    ]
    if missing_asset_ids:
        raise HTTPException(
            status_code=404,
            detail=f"Assets not found: {', '.join(str(candidate_id) for candidate_id in missing_asset_ids)}",
        )
    service = get_conversation_service()
    try:
        detail = service.update_asset_scope(
            conversation_id,
            allowed_asset_ids=normalized_ids,
            primary_asset_id=payload.primary_asset_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return ConversationSummaryView.model_validate(service.to_summary(detail).__dict__)


@router.get("/api/conversations/{conversation_id}", response_model=ConversationDetailView)
def get_conversation(conversation_id: str) -> ConversationDetailView:
    service = get_conversation_service()
    try:
        detail = service.get_conversation(conversation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return ConversationDetailView.model_validate(detail.__dict__)


@router.get("/api/conversations/{conversation_id}/events", response_model=ConversationEventsPageView)
def get_conversation_events(conversation_id: str, offset: int = 0, limit: int = 200, tail: int | None = None) -> ConversationEventsPageView:
    service = get_conversation_service()
    try:
        page = service.get_events_tail(conversation_id, limit=tail) if tail is not None else service.get_events_page(conversation_id, offset=offset, limit=limit)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return ConversationEventsPageView(
        conversation=ConversationSummaryView.model_validate(page.conversation.__dict__),
        events=page.events,
        offset=page.offset,
        limit=page.limit,
        total=page.total,
        has_more_before=page.has_more_before,
        has_more_after=page.has_more_after,
    )


@router.post("/api/conversations/{conversation_id}/events", response_model=ConversationAppendEventsResponse)
def append_conversation_events(conversation_id: str, payload: ConversationAppendEventsRequest) -> ConversationAppendEventsResponse:
    service = get_conversation_service()
    try:
        detail = service.append_events(conversation_id, payload.events)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return ConversationAppendEventsResponse(
        conversation=ConversationSummaryView.model_validate(service.to_summary(detail).__dict__),
        appended_count=len(payload.events),
    )


@router.get("/api/conversations/{conversation_id}/context", response_model=ConversationContextStatusView)
def get_conversation_context(conversation_id: str) -> ConversationContextStatusView:
    service = get_conversation_service()
    try:
        detail = service.get_conversation(conversation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc

    context_manager = ContextManager(service.base_dir / "context")
    events = cast(list[JsonObject], detail.events or [])
    with Session(engine) as session:
        usage = sum_conversation_usage(session, conversation_id)
    token_usage = ConversationTokenUsageView(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens,
        total_tokens=usage.total_tokens,
        measurement="reported" if usage.total_tokens > 0 else "unavailable",
    )
    # Restore the most recent real agent request, never cumulative usage or a
    # title-generation call, so refresh uses the same measurement as live SSE.
    with Session(engine) as session:
        latest = latest_agent_usage(session, conversation_id)
    if latest is not None:
        config = ModelService().load_settings().model_copy(update={"model_name": latest.model_name})
        input_tokens = latest.input_tokens + latest.cache_read_input_tokens + latest.cache_creation_input_tokens
        percent = context_manager.context_percent_for_tokens(input_tokens, config)
        return ConversationContextStatusView(
            context_percent=percent, context_status=context_manager.status_for_percent(percent),
            context_measurement="reported", request_input_tokens=input_tokens,
            cache_read_tokens=latest.cache_read_input_tokens, cache_write_tokens=latest.cache_creation_input_tokens,
            token_usage=token_usage,
        )
    metadata = context_manager.read_metadata(conversation_id)
    source_revision = context_manager.source_revision(events)
    if metadata is None or metadata.source_conversation_revision != source_revision:
        model_config = ModelService().load_settings()
        result = context_manager.prepare_context(conversation_id, events, model_config)
        return ConversationContextStatusView(
            context_percent=result.context_percent,
            context_status=result.context_status,
            token_usage=token_usage,
        )
    return ConversationContextStatusView(
        context_percent=metadata.context_percent,
        context_status=metadata.context_status,
        token_usage=token_usage,
    )


@router.post("/api/conversations/{conversation_id}/rewrite", response_model=ConversationRewriteResponse)
def rewrite_conversation(conversation_id: str, payload: ConversationRewriteRequest) -> ConversationRewriteResponse:
    from app.composition import get_console_app_service

    active_runtimes = [
        runtime
        for runtime in get_console_app_service().runtime_manager.list_runtimes(conversation_id)
        if not runtime.state.is_terminal()
    ]
    if active_runtimes:
        raise HTTPException(status_code=409, detail="当前 Agent 任务尚未结束，不能改写会话历史。")
    service = get_conversation_service()
    try:
        detail = service.truncate_before_event(conversation_id, payload.before_event_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ConversationRewriteResponse(
        conversation=ConversationSummaryView.model_validate(service.to_summary(detail).__dict__),
        events=detail.events,
    )


@router.delete("/api/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_conversation(conversation_id: str, cancel_active: bool = False) -> Response:
    service = get_conversation_service()
    try:
        service.get_conversation(conversation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc

    # Imported lazily because console routes also use get_conversation_service.
    from app.composition import get_console_app_service

    runtime_manager = get_console_app_service().runtime_manager
    active_runtimes = [runtime for runtime in runtime_manager.list_runtimes(conversation_id) if not runtime.state.is_terminal()]
    if active_runtimes and not cancel_active:
        raise HTTPException(
            status_code=409,
            detail="该会话仍有未结束的 Agent 任务。确认停止任务后才能删除。",
        )
    for runtime in active_runtimes:
        runtime_manager.cancel(runtime.runtime_id, reason="Conversation deleted by operator.")

    remaining_active = [runtime for runtime in runtime_manager.list_runtimes(conversation_id) if not runtime.state.is_terminal()]
    if remaining_active:
        raise HTTPException(
            status_code=409,
            detail="已请求停止 Agent 任务；任务完全停止后请再次删除。",
        )

    try:
        service.delete_conversation(conversation_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    runtime_manager.forget_conversation_runtimes(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
