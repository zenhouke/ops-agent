"""Conversation storage composition shared by API and background services."""

from app.services.conversation_service import ConversationService
from app.services.model_service import ModelService
from app.services.storage_paths import storage_directory


def get_conversation_service() -> ConversationService:
    base_dir = storage_directory('OPS_AGENT_CONVERSATIONS_DIR', 'conversations')
    return ConversationService(base_dir=base_dir, model_service=ModelService())
