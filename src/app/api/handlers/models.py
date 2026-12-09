from fastapi import Depends, HTTPException, Response
from sqlmodel import Session

from app.api.schemas import (
    ModelConfigCreate, ModelConfigUpdate, ModelConfigView,
    ModelConnectionTestRequest, ModelConnectionTestResponse,
    ModelDiscoveryRequest, ModelDiscoveryResponse, ModelsView,
)
from app.db.session import get_session
from app.services.model_config_service import ModelConfigConflict, ModelConfigService
from app.services.model_service import ModelService


def to_model_config_view(model_service: ModelService, record) -> ModelConfigView:
    api_key = model_service.decrypt_api_key(record).get_secret_value()
    return ModelConfigView(
        id=record.id or 0, name=record.name, provider=record.provider, base_url=record.base_url,
        api_key_masked=model_service.mask_api_key(api_key), model_name=record.model_name,
        is_default=record.is_default, timeout_seconds=record.timeout_seconds,
        temperature=record.temperature, max_tokens=record.max_tokens,
        prompt_cache_enabled=True, prompt_cache_ttl="ephemeral", description=record.description,
        created_at=record.created_at, updated_at=record.updated_at,
    )


def _http_error(exc: ValueError | LookupError) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ModelConfigConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail="Invalid model configuration")


def list_models(session: Session = Depends(get_session)) -> ModelsView:
    try:
        config, models = ModelConfigService().available(session)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="获取模型列表失败，请检查服务配置。") from exc
    return ModelsView(provider=config.provider.value,
                      selected_model=config.model_name if config.model_name in models else "",
                      available_models=models)


def list_model_config_records(session: Session = Depends(get_session)) -> list[ModelConfigView]:
    service = ModelConfigService()
    return [to_model_config_view(service.models, row) for row in service.list(session)]


def create_model_config_record(payload: ModelConfigCreate, session: Session = Depends(get_session)) -> ModelConfigView:
    service = ModelConfigService()
    try:
        record = service.create(session, payload.model_dump())
    except ValueError as exc:
        session.rollback()
        raise _http_error(exc) from exc
    return to_model_config_view(service.models, record)


def get_model_config_record(config_id: int, session: Session = Depends(get_session)) -> ModelConfigView:
    service = ModelConfigService()
    try:
        record = service.get(session, config_id)
    except LookupError as exc:
        raise _http_error(exc) from exc
    return to_model_config_view(service.models, record)


def update_model_config_record(config_id: int, payload: ModelConfigUpdate,
                               session: Session = Depends(get_session)) -> ModelConfigView:
    service = ModelConfigService()
    try:
        record = service.update(session, config_id, payload.model_dump(exclude_unset=True))
    except (ValueError, LookupError) as exc:
        session.rollback()
        raise _http_error(exc) from exc
    return to_model_config_view(service.models, record)


def delete_model_config_record(config_id: int, session: Session = Depends(get_session)) -> Response:
    try:
        ModelConfigService().delete(session, config_id)
    except (ValueError, LookupError) as exc:
        session.rollback()
        raise _http_error(exc) from exc
    return Response(status_code=204)


def set_default_model_config_record(config_id: int, session: Session = Depends(get_session)) -> ModelConfigView:
    service = ModelConfigService()
    try:
        record = service.set_default(session, config_id)
    except (ValueError, LookupError) as exc:
        session.rollback()
        raise _http_error(exc) from exc
    return to_model_config_view(service.models, record)


def discover_model_configs(payload: ModelDiscoveryRequest,
                           session: Session = Depends(get_session)) -> ModelDiscoveryResponse:
    service = ModelConfigService()
    try:
        config = service.connection_config(session, payload.model_dump())
    except (ValueError, LookupError) as exc:
        raise _http_error(exc) from exc
    try:
        return ModelDiscoveryResponse(models=service.models.discover_models(config))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="获取模型列表失败，请检查服务配置。") from exc


def test_model_config(payload: ModelConnectionTestRequest,
                      session: Session = Depends(get_session)) -> ModelConnectionTestResponse:
    service = ModelConfigService()
    try:
        config = service.connection_config(session, payload.model_dump())
        success = service.models.test_connection(config)
    except (ValueError, LookupError) as exc:
        raise _http_error(exc) from exc
    return ModelConnectionTestResponse(
        success=success,
        message="Streaming and tool calling succeeded" if success else "Streaming or tool calling failed",
    )
