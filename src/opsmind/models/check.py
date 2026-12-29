"""One small real question, to prove that the configured model can be used."""

import sys

from pydantic import BaseModel, Field

from opsmind.models.gateway import FailureCode, ModelError, Prompt
from opsmind.models.select import create_gateway
from opsmind.settings import Settings

ADVICE = {
    FailureCode.NOT_CONFIGURED: "Set OPSMIND_AI_PROVIDER and the key of that provider in .env.",
    FailureCode.BAD_CREDENTIALS: "The provider refused the key. Check it in .env.",
    FailureCode.MODEL_NOT_AVAILABLE: "This key cannot use the model. Check OPSMIND_AI_MODEL.",
    FailureCode.RATE_LIMITED: "The limit of this key was reached. Wait and try again.",
}


class Reading(BaseModel):
    service: str
    failed_requests: int = Field(description="The number of failed requests in the text.")


async def check(settings: Settings) -> int:
    gateway = create_gateway(settings)
    if gateway.provider is not None:
        print(f"Asking {gateway.provider.name} ({gateway.provider.model}) one small question ...")
    prompt = Prompt(
        "Read the service name and the number of failed requests from the text.",
        [("text", "demo-api answered 120 requests. 7 of them failed.")],
        max_output_tokens=2000,
    )
    try:
        answer = await gateway.generate_structured(Reading, prompt, 60)
    except ModelError as error:
        print(f"The AI check failed: {error.code.value}.", file=sys.stderr)
        print(ADVICE.get(error.code, "Try again later."), file=sys.stderr)
        return 1
    if answer.value != Reading(service="demo-api", failed_requests=7):
        print("The model answered in the right format, but the answer is wrong.", file=sys.stderr)
        return 1
    last = answer.attempts[-1]
    print(f"The AI works. {answer.actual_model} answered correctly in {last.duration_ms} ms.")
    print(f"Tokens: {last.usage.input_tokens} in, {last.usage.output_tokens} out.")
    return 0
