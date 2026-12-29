"""AI call ledger, findings and reports."""

from dataclasses import dataclass
from uuid import UUID, uuid4, uuid5

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.errors import NotFoundError
from opsmind.domain.investigation import Claim, ModelUsage, Report
from opsmind.models.gateway import Attempt, FailureCode, ModelError, Provider
from opsmind.persistence.incidents import get_run
from opsmind.persistence.jobs import ClaimedJob, JobQueue
from opsmind.workflows.render import Item

MAX_MODEL_CALLS = 12  # six in the longest run without problems; the rest is for retries
MAX_TOKENS = 200_000


async def load_items(connection: AsyncConnection, run_id: UUID) -> list[Item]:
    rows = await connection.execute(
        text(
            "SELECT id, number, tool, class AS evidence_class, request, result "
            "FROM opsmind.evidence WHERE run_id = :run ORDER BY number"
        ),
        {"run": run_id},
    )
    return [Item.model_validate(dict(row)) for row in rows.mappings()]


@dataclass(frozen=True)
class CallMeter:
    """Reserves each AI call in the database before it is made, so limits survive a restart."""

    queue: JobQueue
    job: ClaimedJob
    purpose: str
    prompt_version: str

    async def begin(self, provider: Provider, largest_size: int) -> UUID:
        ticket = uuid4()

        async def reserve(connection: AsyncConnection) -> None:
            # `save` holds the job row, so two calls cannot take the same last place.
            used = (
                await connection.execute(
                    text(
                        "SELECT count(*) AS calls, coalesce(sum(coalesce(input_tokens + "
                        "output_tokens, reserved_tokens)), 0) AS tokens "
                        "FROM opsmind.model_calls WHERE run_id = :run "
                        # Refused at the door: no work was done. The time limit still ends it.
                        "AND outcome IS DISTINCT FROM 'overloaded'"
                    ),
                    {"run": self.job.run_id},
                )
            ).one()
            if used.calls >= MAX_MODEL_CALLS or used.tokens + largest_size > MAX_TOKENS:
                raise ModelError(FailureCode.BUDGET_EXHAUSTED)
            await connection.execute(
                text(
                    "INSERT INTO opsmind.model_calls (id, tenant_id, run_id, purpose, "
                    "prompt_version, provider, requested_model, reserved_tokens) VALUES "
                    "(:id, :tenant, :run, :purpose, :version, :provider, :model, :reserved)"
                ),
                {
                    "id": ticket,
                    "tenant": self.job.tenant_id,
                    "run": self.job.run_id,
                    "purpose": self.purpose,
                    "version": self.prompt_version,
                    "provider": provider.name,
                    "model": provider.model,
                    "reserved": largest_size,
                },
            )

        await self.queue.save(self.job, reserve)
        return ticket

    async def end(self, ticket: UUID, attempt: Attempt, model: str | None) -> None:
        async def settle(connection: AsyncConnection) -> None:
            await connection.execute(
                text(
                    "UPDATE opsmind.model_calls SET outcome = :outcome, actual_model = :model, "
                    "input_tokens = :input, output_tokens = :output, duration_ms = :duration "
                    "WHERE id = :id"
                ),
                {
                    "id": ticket,
                    "outcome": attempt.outcome,
                    "model": model,
                    "input": attempt.usage.input_tokens,
                    "output": attempt.usage.output_tokens,
                    "duration": attempt.duration_ms,
                },
            )

        await self.queue.save(self.job, settle)


async def usage(connection: AsyncConnection, run_id: UUID) -> ModelUsage:
    row = (
        await connection.execute(
            text(
                "SELECT count(*) AS calls, "
                "count(*) FILTER (WHERE input_tokens IS NULL) AS unknown_calls, "
                "coalesce(sum(input_tokens), 0) AS input_tokens, "
                "coalesce(sum(output_tokens), 0) AS output_tokens, "
                "coalesce(array_agg(DISTINCT provider || ' ' || actual_model) "
                "FILTER (WHERE actual_model IS NOT NULL), '{}') AS models "
                "FROM opsmind.model_calls WHERE run_id = :run"
            ),
            {"run": run_id},
        )
    ).one()
    return ModelUsage.model_validate(dict(row._mapping))


async def save_final_report(connection: AsyncConnection, job: ClaimedJob, report: Report) -> None:
    """The version after a decision. The findings are the same, so they are not stored again."""
    await _insert_report(connection, job, report, 2)


async def _insert_report(
    connection: AsyncConnection, job: ClaimedJob, report: Report, version: int
) -> None:
    await connection.execute(
        text(
            "INSERT INTO opsmind.reports (tenant_id, run_id, version, body) "
            "VALUES (:tenant, :run, :version, CAST(:body AS jsonb))"
        ),
        {
            "tenant": job.tenant_id,
            "run": job.run_id,
            "version": version,
            "body": report.model_dump_json(),
        },
    )


async def save_report(connection: AsyncConnection, job: ClaimedJob, report: Report) -> None:
    items = {item.label: item.id for item in await load_items(connection, job.run_id)}
    scope = {"tenant": job.tenant_id, "run": job.run_id}

    async def save_claims(claims: list[Claim], hypothesis: UUID | None) -> None:
        for claim in claims:
            await connection.execute(
                text(
                    "INSERT INTO opsmind.claims (id, tenant_id, run_id, hypothesis_id, "
                    "evidence_id, label, statement, quote, relation, holds) VALUES (:id, "
                    ":tenant, :run, :hypothesis, :evidence, :label, :statement, :quote, "
                    ":relation, :holds)"
                ),
                {
                    **scope,
                    "id": uuid5(job.run_id, f"claim:{claim.label}"),
                    "hypothesis": hypothesis,
                    "evidence": items.get(claim.evidence),
                    "label": claim.label,
                    "statement": claim.statement,
                    "quote": claim.quote,
                    "relation": claim.relation,
                    "holds": claim.holds,
                },
            )

    await save_claims(report.impact, None)
    for hypothesis in report.hypotheses:
        identifier = uuid5(job.run_id, f"hypothesis:{hypothesis.label}")
        await connection.execute(
            text(
                "INSERT INTO opsmind.hypotheses (id, tenant_id, run_id, label, title, mechanism, "
                "change_id, confidence) VALUES (:id, :tenant, :run, :label, :title, :mechanism, "
                ":change, :confidence)"
            ),
            {
                **scope,
                "id": identifier,
                "label": hypothesis.label,
                "title": hypothesis.title,
                "mechanism": hypothesis.mechanism,
                "change": hypothesis.change_id,
                "confidence": hypothesis.confidence.value,
            },
        )
        await save_claims(hypothesis.claims, identifier)
    await _insert_report(connection, job, report, 1)
    await connection.execute(
        text("UPDATE opsmind.runs SET diagnosis = :diagnosis WHERE id = :run"),
        {"run": job.run_id, "diagnosis": report.diagnosis.value},
    )


async def get_report(
    connection: AsyncConnection, run_id: UUID, version: int | None = None
) -> RowMapping:
    await get_run(connection, run_id)
    row = (
        (
            await connection.execute(
                text(
                    "SELECT version, body, created_at FROM opsmind.reports WHERE run_id = :run "
                    "AND version = coalesce(:version, version) ORDER BY version DESC LIMIT 1"
                ),
                {"run": run_id, "version": version},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotFoundError("This run has no report.")
    return row
