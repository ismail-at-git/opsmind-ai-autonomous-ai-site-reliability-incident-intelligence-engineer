"""Runs an investigation as a job."""

from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import text

from opsmind.domain.export import RunSettings
from opsmind.domain.runs import RunStatus
from opsmind.models.gateway import FailureCode, ModelGateway
from opsmind.persistence import actions
from opsmind.persistence import evidence as ledger
from opsmind.persistence.checkpoints import open_checkpoints
from opsmind.security import digest, new_token
from opsmind.tools.broker import open_broker
from opsmind.worker.context import JobContext, Outcome
from opsmind.workflows.graph import Investigation, Unavailable, advance, build


def _explain(error: Unavailable) -> str:
    text = f"The AI could not be used ({error.code.value}). Nothing was diagnosed."
    if error.code is FailureCode.OVERLOADED:
        return f"{text} Its service is overloaded. Try again in a few minutes."
    if error.wait is None or error.wait < 60:
        return text
    hours = error.wait / 3600
    after = f"{hours:.0f} hours" if hours >= 1.5 else f"{error.wait / 60:.0f} minutes"
    return f"{text} The limit of your AI plan was reached. It allows more in about {after}."


def investigation(
    reader_url: str, models: Path | None, gateway: ModelGateway
) -> Callable[[JobContext], Awaitable[Outcome]]:
    async def handler(context: JobContext) -> Outcome:
        queue, job = context.queue, context.job
        token = new_token()
        async with queue.database.tenant(job.tenant_id) as connection:
            scope = await ledger.run_scope(connection, job.run_id)
            if scope is None:
                raise RuntimeError("the incident has no dataset")
            row = (
                await connection.execute(
                    text(
                        "SELECT r.thread_id, r.profile, r.memory, r.search_mode, r.rerank, "
                        "i.title || '. ' || i.description AS reported FROM opsmind.runs r "
                        "JOIN opsmind.incidents i "
                        "ON i.id = r.incident_id WHERE r.id = :run"
                    ),
                    {"run": job.run_id},
                )
            ).one()
            proposal = await actions.for_run(connection, job.run_id)
            await ledger.grant_capability(connection, job, scope, digest(token))
        try:
            async with (
                open_checkpoints(queue.database.engine.url, job.run_id) as saver,
                open_broker(reader_url, token, models) as broker,
            ):
                work = Investigation(
                    context,
                    gateway,
                    broker,
                    scope,
                    RunSettings.model_validate(dict(row._mapping)),
                    row.reported,
                )
                try:
                    final = await advance(
                        build(work, saver),
                        row.thread_id,
                        may_continue=proposal is not None
                        and (proposal.decision is not None or proposal.expired),
                    )
                except Unavailable as error:
                    return Outcome(
                        RunStatus.FAILED,
                        _explain(error),
                        f"provider_unavailable:{error.code.value}",
                    )
        finally:
            async with queue.database.tenant(job.tenant_id) as connection:
                await ledger.revoke_capabilities(connection, job.run_id)
        if final is None:
            async with queue.database.tenant(job.tenant_id) as connection:
                proposal = await actions.for_run(connection, job.run_id)
            if proposal is None:
                raise RuntimeError("the proposal is missing")
            return Outcome(
                RunStatus.WAITING_APPROVAL,
                f"Waiting for a person to decide about {proposal.proposal.setting}.",
                wake_at=proposal.expires_at,
            )
        if reason := final.get("stopped"):
            return Outcome(RunStatus.PARTIAL, f"Finished early ({reason}).", reason)
        return Outcome()

    return handler
