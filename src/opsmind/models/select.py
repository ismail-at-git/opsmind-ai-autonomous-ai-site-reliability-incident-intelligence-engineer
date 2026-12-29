"""Builds the provider named in the settings."""

from opsmind.models.gateway import ModelGateway
from opsmind.settings import Settings


def create_gateway(settings: Settings) -> ModelGateway:
    """A missing provider or key gives a gateway that reports `not_configured`."""
    # Imported only when used, because each SDK takes a moment to load.
    if settings.ai_provider == "gemini" and settings.gemini_api_key:
        from opsmind.models.gemini import GeminiProvider

        return ModelGateway(
            GeminiProvider(settings.gemini_api_key.get_secret_value(), settings.ai_model)
        )
    if settings.ai_provider == "claude" and settings.claude_api_key:
        from opsmind.models.claude import ClaudeProvider

        return ModelGateway(
            ClaudeProvider(settings.claude_api_key.get_secret_value(), settings.ai_model)
        )
    return ModelGateway(None)
