"""Which optional features are set up. It never contains a key."""

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from opsmind.api.sessions import ActorDep, DatabaseDep
from opsmind.domain.export import Prices
from opsmind.models.gateway import DEFAULT_MODELS
from opsmind.settings import Settings


class AiStatus(BaseModel):
    provider: str | None = None
    model: str | None = None
    key_present: bool = False  # present is not the same as accepted by the provider


def prices(settings: Settings) -> Prices | None:
    if settings.ai_input_price is None or settings.ai_output_price is None:
        return None
    return Prices(
        version=settings.ai_price_version,
        input=settings.ai_input_price,
        output=settings.ai_output_price,
    )


class LibraryStatus(BaseModel):
    runbooks: int
    embedding_model: str
    indexed_at: datetime


class CapabilitiesResponse(BaseModel):
    ai: AiStatus
    library: LibraryStatus | None


def ai_status(settings: Settings) -> AiStatus:
    if settings.ai_provider is None:
        return AiStatus()
    keys = {"gemini": settings.gemini_key_present, "claude": settings.claude_key_present}
    return AiStatus(
        provider=settings.ai_provider,
        model=settings.ai_model or DEFAULT_MODELS[settings.ai_provider],
        key_present=keys[settings.ai_provider],
    )


router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@router.get("/capabilities")
async def capabilities(
    request: Request, actor: ActorDep, database: DatabaseDep
) -> CapabilitiesResponse:
    async with database.tenant(actor.tenant_id) as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT embedding_model, created_at AS indexed_at, "
                    "(SELECT count(DISTINCT key) FROM opsmind.documents) AS runbooks "
                    "FROM opsmind.library_indexes WHERE published"
                )
            )
        ).one_or_none()
    library = LibraryStatus.model_validate(dict(row._mapping)) if row is not None else None
    return CapabilitiesResponse(ai=request.app.state.ai, library=library)
