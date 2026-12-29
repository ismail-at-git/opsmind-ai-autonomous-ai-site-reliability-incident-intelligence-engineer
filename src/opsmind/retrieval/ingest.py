"""Builds a tenant's runbook library. It becomes visible completely or not at all."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import Connection, create_engine, text

from opsmind.retrieval.documents import (
    CHUNKER_VERSION,
    Document,
    embedded_text,
    identifiers,
    read_library,
    split,
)
from opsmind.retrieval.encoders import Encoder


@dataclass(frozen=True)
class Ingested:
    documents: int
    passages: int
    truncated: int
    changed: bool


def ingest(url: str, tenant: str, folder: Path, encoder: Encoder) -> Ingested:
    documents = read_library(folder)
    fingerprint = hashlib.sha256(
        json.dumps(
            [CHUNKER_VERSION, encoder.label, sorted(d.fingerprint for d in documents)]
        ).encode()
    ).hexdigest()
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            tenant_id = connection.scalar(
                text("SELECT id FROM opsmind.tenants WHERE slug = :slug FOR UPDATE"),
                {"slug": tenant},
            )
            if tenant_id is None:
                raise ValueError(f"there is no tenant named {tenant}")
            known = connection.execute(
                text(
                    "SELECT id, published FROM opsmind.library_indexes "
                    "WHERE tenant_id = :tenant AND fingerprint = :fingerprint"
                ),
                {"tenant": tenant_id, "fingerprint": fingerprint},
            ).one_or_none()
            index_id = (
                _build(connection, tenant_id, fingerprint, documents, encoder)
                if known is None
                else known.id
            )
            if known is None or not known.published:
                _publish(connection, tenant_id, index_id)
            counts = connection.execute(
                text(
                    "SELECT count(*) AS passages, count(*) FILTER (WHERE truncated) AS truncated "
                    "FROM opsmind.passages WHERE index_id = :index"
                ),
                {"index": index_id},
            ).one()
    finally:
        engine.dispose()
    changed = known is None or not known.published
    return Ingested(len(documents), counts.passages, counts.truncated, changed)


def _build(
    connection: Connection,
    tenant_id: UUID,
    fingerprint: str,
    documents: list[Document],
    encoder: Encoder,
) -> UUID:
    index_id: UUID = connection.execute(
        text(
            "INSERT INTO opsmind.library_indexes "
            "(tenant_id, fingerprint, chunker_version, embedding_model) "
            "VALUES (:tenant, :fingerprint, :chunker, :model) RETURNING id"
        ),
        {
            "tenant": tenant_id,
            "fingerprint": fingerprint,
            "chunker": CHUNKER_VERSION,
            "model": encoder.label,
        },
    ).scalar_one()
    for document in documents:
        document_id = _store(connection, tenant_id, document)
        passages = split(document, encoder.count_tokens)
        if not passages:
            continue
        vectors = encoder.encode([embedded_text(p.heading, p.text) for p in passages])
        connection.execute(
            text(
                "INSERT INTO opsmind.passages (index_id, id, tenant_id, document_id, heading, "
                "start_line, end_line, text, tokens, truncated, identifiers, embedding) VALUES "
                "(:index, :id, :tenant, :document, :heading, :start, :end, :text, :tokens, "
                ":truncated, :identifiers, CAST(:embedding AS extensions.vector))"
            ),
            [
                {
                    "index": index_id,
                    "id": uuid5(document_id, f"{CHUNKER_VERSION}:{p.start_line}-{p.end_line}"),
                    "tenant": tenant_id,
                    "document": document_id,
                    "heading": p.heading,
                    "start": p.start_line,
                    "end": p.end_line,
                    "text": p.text,
                    "tokens": p.tokens,
                    "truncated": p.truncated,
                    "identifiers": identifiers(p.text),
                    "embedding": json.dumps(vector),
                }
                for p, vector in zip(passages, vectors, strict=True)
            ],
        )
    return index_id


def _store(connection: Connection, tenant_id: UUID, document: Document) -> UUID:
    header = document.header
    known = connection.execute(
        text(
            "SELECT id, fingerprint FROM opsmind.documents "
            "WHERE tenant_id = :tenant AND key = :key AND version = :version"
        ),
        {"tenant": tenant_id, "key": header.id, "version": header.version},
    ).one_or_none()
    if known is not None:
        if known.fingerprint != document.fingerprint:
            raise ValueError(f"{document.path} changed without a new version number")
        return UUID(str(known.id))
    document_id: UUID = connection.execute(
        text(
            "INSERT INTO opsmind.documents (tenant_id, key, version, fingerprint, path, title, "
            "owner, service, environment, effective_from, effective_to, content) VALUES "
            "(:tenant, :id, :version, :fingerprint, :path, :title, :owner, :service, "
            ":environment, :effective_from, :effective_to, :content) RETURNING id"
        ),
        {
            **header.model_dump(),
            "tenant": tenant_id,
            "fingerprint": document.fingerprint,
            "path": document.path,
            "content": document.content,
        },
    ).scalar_one()
    return document_id


def _publish(connection: Connection, tenant_id: UUID, index_id: UUID) -> None:
    for published, condition in ((False, "published AND id <> :index"), (True, "id = :index")):
        connection.execute(
            text(
                "UPDATE opsmind.library_indexes SET published = :published "
                f"WHERE tenant_id = :tenant AND {condition}"
            ),
            {"published": published, "tenant": tenant_id, "index": index_id},
        )
