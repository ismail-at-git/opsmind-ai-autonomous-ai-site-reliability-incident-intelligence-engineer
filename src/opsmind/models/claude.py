"""Anthropic Claude through the official SDK."""

import anthropic
from pydantic import BaseModel

from opsmind.models.gateway import (
    DEFAULT_MODELS,
    FailureCode,
    ModelError,
    RawAnswer,
    Usage,
    wait_from,
)


class ClaudeProvider:
    name = "claude"

    def __init__(self, api_key: str, model: str | None = None, base_url: str | None = None) -> None:
        self.model = model or DEFAULT_MODELS[self.name]
        # The gateway does the retrying, so that every attempt is counted.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url, max_retries=0)

    async def ask(
        self, system: str, user: str, schema: type[BaseModel], max_tokens: int, timeout: float
    ) -> RawAnswer:
        try:
            message = await self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)},
                },
                timeout=timeout,
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise ModelError(FailureCode.BAD_CREDENTIALS) from None
        except anthropic.NotFoundError:
            raise ModelError(FailureCode.MODEL_NOT_AVAILABLE) from None
        except anthropic.RateLimitError as error:
            wait = wait_from(error.response.headers.get("retry-after"))
            raise ModelError(FailureCode.RATE_LIMITED, wait=wait) from None
        except anthropic.APITimeoutError:
            raise ModelError(FailureCode.TIMEOUT) from None
        except anthropic.APIStatusError as error:
            if error.status_code in {503, 529}:
                raise ModelError(FailureCode.OVERLOADED) from None
            broken = error.status_code >= 500
            code = FailureCode.UNREACHABLE if broken else FailureCode.PROVIDER_ERROR
            raise ModelError(code) from None
        except anthropic.APIConnectionError:
            raise ModelError(FailureCode.UNREACHABLE) from None
        usage = Usage(message.usage.input_tokens, message.usage.output_tokens)
        match message.stop_reason:
            case "end_turn":
                text = "".join(block.text for block in message.content if block.type == "text")
                return RawAnswer(text, message.model, usage)
            case "refusal":
                raise ModelError(FailureCode.REFUSED, usage)
            case "max_tokens":
                raise ModelError(FailureCode.TRUNCATED, usage)
            case "schema_enforcement_failed":
                raise ModelError(FailureCode.INVALID_OUTPUT, usage)
        raise ModelError(FailureCode.PROVIDER_ERROR, usage)
