"""Finds earlier incidents that a person has reviewed."""

import asyncio
import math
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from opsmind.adapters.simulated import Scope
from opsmind.domain import evidence as e
from opsmind.retrieval.encoders import ModelsMissing
from opsmind.retrieval.search import WORDS, Models, fuse

COMPARED = 50

# Only incidents from before this one, and never one from the same dataset.
ELIGIBLE = f"""
SELECT v.id, v.run_id, v.report_version, v.service, v.as_of, v.title, v.symptoms, v.cause,
    v.outcome, v.caveats, words @@ {WORDS} AS matches, ts_rank_cd(words, {WORDS}) AS rank
FROM opsmind.episodes v JOIN opsmind.snapshots s ON s.id = :snapshot
    CROSS JOIN LATERAL to_tsvector('english',
        concat_ws(' ', v.service, v.title, v.symptoms, v.cause)) words
WHERE v.revoked_at IS NULL AND v.as_of < s.clock AND v.snapshot_id <> s.id
    AND (CAST(:id AS uuid) IS NULL OR v.id = :id)
ORDER BY v.as_of DESC, v.id LIMIT :compared
"""


class ReviewedIncidents:
    def __init__(self, engine: AsyncEngine, scope: Scope, models: Models) -> None:
        self.engine = engine
        self.scope = scope
        self.models = models

    async def run(self, request: e.SearchReviewedIncidents | e.GetEpisode) -> e.ToolResult:
        by_id = isinstance(request, e.GetEpisode)
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "SELECT set_config('opsmind.tenant_id', :tenant, true), "
                    "set_config('opsmind.snapshot_id', :snapshot, true)"
                ),
                {"tenant": str(self.scope.tenant_id), "snapshot": str(self.scope.snapshot_id)},
            )
            found = await connection.execute(
                text(ELIGIBLE),
                {
                    "snapshot": self.scope.snapshot_id,
                    "id": request.episode_id if isinstance(request, e.GetEpisode) else None,
                    "query": "" if isinstance(request, e.GetEpisode) else request.query,
                    "compared": COMPARED,
                },
            )
            rows = list(found.mappings())
        episodes = {row["id"]: e.Episode.model_validate(dict(row)) for row in rows}
        order = list(episodes)
        path = "by_id"
        if isinstance(request, e.SearchReviewedIncidents):
            words = sorted((r for r in rows if r["matches"]), key=lambda r: -r["rank"])
            meaning = await asyncio.to_thread(self._by_meaning, request.query, [*episodes.values()])
            path = "lexical_only" if meaning is None else "hybrid"
            order = fuse([row["id"] for row in words], [item.id for item in meaning or []])
            order = order[: request.limit]
        chosen = [episodes[item] for item in order]
        return e.ToolResult(
            status=e.ResultStatus.OK if chosen else e.ResultStatus.EMPTY,
            data=e.Episodes(path=path, episodes=chosen),
            source_ids=[str(item.id) for item in chosen],
            truncated=not by_id and len(rows) > len(chosen),
            notes=["Earlier incidents suggest what to check. They prove nothing about this one."],
        )

    def _by_meaning(self, query: str, episodes: Sequence[e.Episode]) -> list[e.Episode] | None:
        """Closest first. None when the model is missing."""
        if not episodes:
            return []
        try:
            encoder = self.models.encoder()
        except ModelsMissing:
            return None
        texts = [f"{item.title}. {item.symptoms} {item.cause}" for item in episodes]
        wanted, *vectors = encoder.encode([query, *texts])
        scored = zip((math.sumprod(wanted, vector) for vector in vectors), episodes, strict=True)
        return [item for _, item in sorted(scored, key=lambda pair: -pair[0])]
