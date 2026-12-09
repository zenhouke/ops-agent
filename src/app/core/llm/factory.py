from app.core.llm.base import SupportsCompletion
from app.shared.schemas import ModelConfig
from app.shared.enums import ModelProvider


def require_supported_provider(provider: ModelProvider) -> None:
    if provider not in {ModelProvider.ANTHROPIC, ModelProvider.OPENAI_RESPONSES, ModelProvider.OPENAI_COMPATIBLE}:
        raise ValueError("Supported model services are Anthropic Messages, OpenAI Chat Completions and OpenAI Responses.")


def build_llm_provider(config: ModelConfig) -> SupportsCompletion:
    require_supported_provider(config.provider)
    if config.provider == ModelProvider.OPENAI_COMPATIBLE:
        from app.core.llm.providers.openai_chat import OpenAIChatProvider

        return OpenAIChatProvider()
    if config.provider == ModelProvider.OPENAI_RESPONSES:
        from app.core.llm.providers.openai_responses import OpenAIResponsesProvider

        return OpenAIResponsesProvider()
    from app.core.llm.providers.anthropic import AnthropicLLMProvider

    return AnthropicLLMProvider()
