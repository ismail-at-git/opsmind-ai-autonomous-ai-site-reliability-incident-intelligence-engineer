"""Google Gemini through the official SDK's Interactions API."""

from typing import Any

from google import genai
from google.genai import types

# This API raises its own exceptions, not google.genai.errors. The SDK has no public name for them,
# so the contract tests watch this import.
from google.genai._interactions_errors import APIConnectionError, APIError, APITimeoutError
from pydantic import BaseModel

from opsmind.models.gateway import (
    DEFAULT_MODELS,
    FailureCode,
    ModelError,
    RawAnswer,
    Usage,
    wait_from,
)


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str | None = None, base_url: str | None = None) -> None:
        self.model = model or DEFAULT_MODELS[self.name]
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                base_url=base_url,
                # The gateway retries and counts. The SDK would otherwise try 5 times unseen.
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    async def ask(
        self, system: str, user: str, schema: type[BaseModel], max_tokens: int, timeout: float
    ) -> RawAnswer:
        try:
            result: Any = await self._client.aio.interactions.create(
                model=self.model,
                system_instruction=system,
                input=user,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema.model_json_schema(),
                },
                generation_config={"max_output_tokens": max_tokens, "thinking_level": "medium"},
                store=False,  # the default keeps every request on Google's servers
                timeout=timeout,
            )
        except APITimeoutError:
            raise ModelError(FailureCode.TIMEOUT) from None
        except APIConnectionError:
            raise ModelError(FailureCode.UNREACHABLE) from None
        except APIError as error:
            response = getattr(error, "response", None)
            header = response.headers.get("retry-after") if response is not None else None
            wait = wait_from(header, f"{error.message} {error.body}")
            raise ModelError(_code(error.status_code), wait=wait) from None
        usage = Usage()
        if result.usage is not None and result.usage.total_output_tokens is not None:
            thinking = result.usage.total_thought_tokens or 0
            usage = Usage(
                result.usage.total_input_tokens, result.usage.total_output_tokens + thinking
            )
        if result.status == "incomplete":
            raise ModelError(FailureCode.TRUNCATED, usage)
        if result.status != "completed":
            raise ModelError(FailureCode.PROVIDER_ERROR, usage)
        if not result.output_text:
            raise ModelError(FailureCode.REFUSED, usage)
        return RawAnswer(result.output_text, result.model or "unknown", usage)


def _code(status: int | None) -> FailureCode:
    match status:
        case 401 | 403:
            return FailureCode.BAD_CREDENTIALS
        case 404:
            return FailureCode.MODEL_NOT_AVAILABLE
        case 429:
            return FailureCode.RATE_LIMITED
        case 408 | 504:
            return FailureCode.TIMEOUT
        case 503 | 529:
            return FailureCode.OVERLOADED
        case 500 | 502:
            return FailureCode.UNREACHABLE
    return FailureCode.PROVIDER_ERROR
