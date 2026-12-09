from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from app.core.llm.factory import require_supported_provider
from app.db.models import ModelConfigRecord
from app.db.repositories import models as repository
from app.services.model_service import ModelService
from app.shared.schemas import ModelConfig


class ModelConfigConflict(ValueError):
    pass


class ModelConfigService:
    def __init__(self) -> None:
        self.models = ModelService()

    def list(self, session: Session) -> list[ModelConfigRecord]:
        return repository.list_model_configs(session)

    def get(self, session: Session, config_id: int) -> ModelConfigRecord:
        record = repository.get_model_config(session, config_id)
        if record is None:
            raise LookupError("Model config not found")
        return record

    def available(self, session: Session) -> tuple[ModelConfig, list[str]]:
        try:
            record = repository.get_default_model_config(session)
        except OperationalError:
            record = None
        config = self.models.from_record(record) if record is not None else self.models.load_settings()
        return config, self.models.discover_models(config)

    @staticmethod
    def validate(config: ModelConfig) -> None:
        require_supported_provider(config.provider)
        endpoint = urlsplit(config.base_url.strip())
        if endpoint.scheme not in {"http", "https"} or not endpoint.netloc or endpoint.username or endpoint.password:
            raise ValueError("请输入有效的 HTTP(S) API 服务地址。")
        if not config.api_key.get_secret_value().strip():
            raise ValueError("请填写 API Key。")
        if config.timeout_seconds <= 0 or config.max_tokens <= 0 or not 0 <= config.temperature <= 1:
            raise ValueError("Timeout and max tokens must be positive. Temperature must be between 0 and 1.")

    def create(self, session: Session, values: Mapping[str, Any]) -> ModelConfigRecord:
        config = ModelConfig(**values)
        self.validate(config)
        config.is_default = config.is_default or repository.get_default_model_config(session) is None
        return repository.create_model_config(session, **self.models.to_record_payload(config))

    def update(self, session: Session, config_id: int, values: Mapping[str, Any]) -> ModelConfigRecord:
        record = self.get(session, config_id)
        updates = {key: value for key, value in values.items() if value is not None}
        config = ModelConfig.model_validate({**self.models.from_record(record).model_dump(), **updates})
        self.validate(config)
        if "api_key" in updates:
            version, encrypted = self.models.encrypt_api_key(config.api_key)
            updates.update(api_key_encryption_version=version, encrypted_api_key=encrypted)
            del updates["api_key"]
        updated = repository.update_model_config(session, config_id, **updates)
        if updated is None:
            raise LookupError("Model config not found")
        return updated

    def delete(self, session: Session, config_id: int) -> None:
        if self.get(session, config_id).is_default:
            raise ModelConfigConflict("Select another default model before deleting this one")
        repository.delete_model_config(session, config_id)

    def set_default(self, session: Session, config_id: int) -> ModelConfigRecord:
        record = self.get(session, config_id)
        self.validate(self.models.from_record(record))
        updated = repository.set_default_model_config(session, config_id)
        if updated is None:
            raise LookupError("Model config not found")
        return updated

    def connection_config(self, session: Session, values: Mapping[str, Any]) -> ModelConfig:
        fields = dict(values)
        config_id = fields.pop("config_id", None)
        key = fields.get("api_key")
        if key is None and config_id is not None:
            key = self.models.decrypt_api_key(self.get(session, config_id))
        if key is None:
            raise ValueError("请填写 API Key。")
        fields["api_key"] = key
        fields.setdefault("model_name", "")
        config = ModelConfig(**fields)
        self.validate(config)
        return config
