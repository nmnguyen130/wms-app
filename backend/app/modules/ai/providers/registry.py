from app.core.config import settings
from app.modules.ai.providers.base import LLMProvider
from app.modules.ai.providers.gemini import GeminiProvider
from app.modules.ai.providers.openai_compatible import OpenAICompatibleProvider

_provider_override: LLMProvider | None = None
_override_active: bool = False


def set_ai_provider_override(provider: LLMProvider | None, *, active: bool = True) -> None:
    """Test hook to inject a mock LLMProvider or force disabled mode."""
    global _provider_override, _override_active
    _provider_override = provider
    _override_active = active


def clear_ai_provider_override() -> None:
    global _provider_override, _override_active
    _provider_override = None
    _override_active = False


def get_ai_provider() -> LLMProvider | None:
    if _override_active:
        return _provider_override
    if not settings.AI_ENABLED or settings.AI_PROVIDER == "disabled":
        return None
    api_key = settings.AI_API_KEY.get_secret_value() if settings.AI_API_KEY else ""
    if settings.AI_PROVIDER == "gemini":
        if not api_key:
            return None
        return GeminiProvider(
            api_key=api_key,
            model=settings.AI_MODEL,
            vision_model=settings.AI_VISION_MODEL,
            base_url=settings.AI_BASE_URL,
            timeout_seconds=settings.AI_TIMEOUT_SECONDS,
        )
    if settings.AI_PROVIDER == "openai_compatible":
        return OpenAICompatibleProvider(
            base_url=settings.AI_BASE_URL,
            api_key=api_key,
            model=settings.AI_MODEL,
            vision_model=settings.AI_VISION_MODEL,
            timeout_seconds=settings.AI_TIMEOUT_SECONDS,
        )
    return None
