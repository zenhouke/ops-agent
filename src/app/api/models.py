from fastapi import APIRouter

from app.api.handlers.models import (
    create_model_config_record, delete_model_config_record, discover_model_configs,
    get_model_config_record, list_model_config_records, list_models,
    set_default_model_config_record, test_model_config, to_model_config_view, update_model_config_record,
)
from app.api.schemas import ModelConfigView

router = APIRouter()
router.add_api_route("/api/models", list_models, methods=["GET"])
router.add_api_route("/api/model-configs", list_model_config_records, methods=["GET"], response_model=list[ModelConfigView])
router.add_api_route("/api/model-configs", create_model_config_record, methods=["POST"], status_code=201, response_model=ModelConfigView)
router.add_api_route("/api/model-configs/{config_id}", get_model_config_record, methods=["GET"], response_model=ModelConfigView)
router.add_api_route("/api/model-configs/{config_id}", update_model_config_record, methods=["PUT"], response_model=ModelConfigView)
router.add_api_route("/api/model-configs/{config_id}", delete_model_config_record, methods=["DELETE"], status_code=204)
router.add_api_route("/api/model-configs/{config_id}/default", set_default_model_config_record, methods=["POST"], response_model=ModelConfigView)
router.add_api_route("/api/model-configs/discover", discover_model_configs, methods=["POST"])
router.add_api_route("/api/model-configs/test", test_model_config, methods=["POST"])

__all__ = [
    "router", "create_model_config_record", "delete_model_config_record", "discover_model_configs",
    "get_model_config_record", "list_model_config_records", "list_models", "set_default_model_config_record",
    "test_model_config", "to_model_config_view", "update_model_config_record",
]
