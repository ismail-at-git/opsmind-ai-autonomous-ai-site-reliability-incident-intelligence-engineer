"""Finds runbook passages by meaning, by words, or both. It returns exact text, never a summary."""

import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from opsmind.adapters.simulated import Scope, ScopeError
from opsmind.domain import evidence as e
from opsmind.retrieval.documents import embedded_text, identifiers
from opsmind.retrieval.encoders import Encoder, ModelsMissing, Reranker

logger = logging.getLogger(__name__)

PER_BRANCH = 20
RRF_K = 60

# Every filter comes before ranking, so an excluded passage can never use up a place.
# For each runbook only the version in force at the incident's own time counts.
ELIGIBLE = """
WITH current AS (
    SELECT DISTINCT ON (d.key) d.* FROM opsmind.documents d, opsmind.snapshots s
    WHERE EXISTS (SELECT FROM opsmind.passages p WHERE p.index_id = :index AND p.document_id = d.id)
        AND d.effective_from <= s.clock AND (d.effective_to IS NULL OR d.effective_to > s.clock)
    ORDER BY d.key, d.effective_from DESC, d.version DESC
), eligible AS (
    SELECT p.*, d.key, d.version, d.fingerprint, d.title, d.service
    FROM opsmind.passages p JOIN current d ON d.id = p.document_id, opsmind.snapshots s
    WHERE p.index_id = :index AND (d.service IS NULL OR d.service = ANY(:services))
        AND (d.environment IS NULL OR d.environment = s.environment)
)
"""
COLUMNS = "id, key, version, fingerprint, title, service, heading, start_line, end_line, text"
# Any of the words may match; the plain form would require all of them.
WORDS = "replace(plainto_tsquery('english', :query)::text, '&', '|')::tsquery"
EXACT = "(identifiers && CAST(:wanted AS text[]))"


class Models(Protocol):
    def encoder(self) -> Encoder: ...
    def reranker(self) -> Reranker: ...


def fuse(*rankings: Sequence[UUID]) -> list[UUID]:
    """Reciprocal rank fusion. It compares positions, because the raw scores are not comparable."""
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda item: (-scores[item], item))


class RunbookSearch:
    def __init__(self, engine: AsyncEngine, scope: Scope, models: Models) -> None:
        self.engine = engine
        self.scope = scope
        self.models = models
        self._one_at_a_time = asyncio.Lock()

    async def run(self, request: e.SearchDocs | e.GetPassage) -> e.ToolResult:
        if isinstance(request, e.GetPassage):
            return await self._passage(request)
        if request.service is not None and request.service not in self.scope.services:
            raise ScopeError
        async with self._one_at_a_time:
            return await self._search(request)

    async def _search(self, request: e.SearchDocs) -> e.ToolResult:
        async with self.engine.begin() as connection:
            index = await self._index(connection)
        if index is None:
            return e.ToolResult(status=e.ResultStatus.UNAVAILABLE, error_code="no_library")

        notes = []
        encoder = await self._encoder(index["embedding_model"])
        if encoder is None:
            if request.mode == "dense":
                return e.ToolResult(status=e.ResultStatus.UNAVAILABLE, error_code="models_missing")
            notes.append("The search models are missing, so only matching words were used.")
        vector = (await asyncio.to_thread(encoder.encode, [request.query]))[0] if encoder else None

        dense: Sequence[RowMapping] = []
        lexical: Sequence[RowMapping] = []
        async with self.engine.begin() as connection:
            values = {**await self._enter(connection, request.service), "index": index["id"]}
            if vector is not None:
                dense = await self._rows(
                    connection,
                    f"SELECT {COLUMNS} FROM eligible ORDER BY embedding "
                    "OPERATOR(extensions.<=>) CAST(:vector AS extensions.vector), id LIMIT :n",
                    {**values, "vector": json.dumps(vector)},
                )
            wanted = identifiers(request.query)
            if request.mode == "hybrid":
                lexical = await self._rows(
                    connection,
                    f"SELECT *, {EXACT} AS exact FROM eligible WHERE words @@ {WORDS} OR {EXACT} "
                    f"ORDER BY {EXACT} DESC, ts_rank_cd(words, {WORDS}) DESC, id LIMIT :n",
                    {**values, "query": request.query, "wanted": wanted},
                )

        rows = {row["id"]: row for row in [*dense, *lexical]}
        order = fuse([row["id"] for row in dense], [row["id"] for row in lexical])[:PER_BRANCH]
        candidates = self._candidates(order, dense, lexical)
        reranker = await self._reranker() if request.rerank and order else None
        if request.rerank and order and reranker is None:
            notes.append("The results were not reranked, because that model is missing.")
        if reranker is not None:
            texts = [embedded_text(rows[item]["heading"], rows[item]["text"]) for item in order]
            scores = await asyncio.to_thread(reranker.score, request.query, texts)
            for candidate, score in zip(candidates, scores, strict=True):
                candidate.rerank_score = round(score, 4)
            candidates.sort(key=lambda c: (-(c.rerank_score or 0.0), c.fused_rank))
        # A passage that names the same error code or setting must not lose to similar wording.
        candidates.sort(key=lambda c: not c.exact_identifier)

        passages = [_passage(rows[c.passage_id]) for c in candidates[: request.limit]]
        path = "lexical_only" if vector is None else request.mode
        return e.ToolResult(
            status=e.ResultStatus.OK if passages else e.ResultStatus.EMPTY,
            data=e.Passages(
                path=path,
                index=index["fingerprint"][:12],
                embedding_model=encoder.label if encoder else None,
                reranking_model=reranker.label if reranker else None,
                passages=passages,
                candidates=candidates,
            ),
            source_ids=[str(passage.id) for passage in passages],
            truncated=len(candidates) > len(passages),
            notes=[
                *notes,
                "These are the closest passages. They may still not be relevant.",
                "Runbooks describe what to check. They do not show what happened.",
            ],
        )

    async def _passage(self, request: e.GetPassage) -> e.ToolResult:
        async with self.engine.begin() as connection:
            index = await self._index(connection)
            if index is None:
                return e.ToolResult(status=e.ResultStatus.UNAVAILABLE, error_code="no_library")
            rows = await self._rows(
                connection,
                f"SELECT {COLUMNS} FROM eligible WHERE id = :id LIMIT :n",
                {
                    **await self._enter(connection, None),
                    "index": index["id"],
                    "id": request.passage_id,
                },
            )
        if not rows:
            return e.ToolResult(status=e.ResultStatus.EMPTY)
        return e.ToolResult(
            status=e.ResultStatus.OK,
            data=e.PassageText(passage=_passage(rows[0])),
            source_ids=[str(request.passage_id)],
        )

    async def _enter(self, connection: AsyncConnection, service: str | None) -> dict[str, Any]:
        await connection.execute(
            text(
                "SELECT set_config('opsmind.tenant_id', :tenant, true), "
                "set_config('opsmind.snapshot_id', :snapshot, true)"
            ),
            {"tenant": str(self.scope.tenant_id), "snapshot": str(self.scope.snapshot_id)},
        )
        return {"services": [service] if service else sorted(self.scope.services)}

    async def _index(self, connection: AsyncConnection) -> RowMapping | None:
        await self._enter(connection, None)
        found = await connection.execute(
            text(
                "SELECT id, fingerprint, embedding_model FROM opsmind.library_indexes "
                "WHERE published"
            )
        )
        return found.mappings().one_or_none()

    async def _rows(
        self, connection: AsyncConnection, sql: str, values: dict[str, Any]
    ) -> Sequence[RowMapping]:
        found = await connection.execute(text(ELIGIBLE + sql), {"n": PER_BRANCH, **values})
        return found.mappings().all()

    async def _encoder(self, index_model: str) -> Encoder | None:
        """None also when the index was built with another model: vectors must not be mixed."""
        try:
            encoder = await asyncio.to_thread(self.models.encoder)
        except ModelsMissing as error:
            logger.warning("%s", error)
            return None
        if encoder.label != index_model:
            logger.warning("the library was indexed with another model; run ingest again")
            return None
        return encoder

    async def _reranker(self) -> Reranker | None:
        try:
            return await asyncio.to_thread(self.models.reranker)
        except ModelsMissing as error:
            logger.warning("%s", error)
            return None

    @staticmethod
    def _candidates(
        order: list[UUID], dense: Sequence[RowMapping], lexical: Sequence[RowMapping]
    ) -> list[e.Candidate]:
        dense_ranks = {row["id"]: rank for rank, row in enumerate(dense, start=1)}
        lexical_ranks = {row["id"]: rank for rank, row in enumerate(lexical, start=1)}
        exact = {row["id"] for row in lexical if row["exact"]}
        return [
            e.Candidate(
                passage_id=item,
                dense_rank=dense_ranks.get(item),
                lexical_rank=lexical_ranks.get(item),
                fused_rank=rank,
                exact_identifier=item in exact,
            )
            for rank, item in enumerate(order, start=1)
        ]


def _passage(row: RowMapping) -> e.Passage:
    return e.Passage(
        id=row["id"],
        document=row["key"],
        version=row["version"],
        document_fingerprint=row["fingerprint"],
        title=row["title"],
        service=row["service"],
        heading=row["heading"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        text=row["text"],
    )
