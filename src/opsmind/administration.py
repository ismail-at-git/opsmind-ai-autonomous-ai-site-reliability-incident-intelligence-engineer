"""Account setup by whoever controls the server. Uses the schema owner, never the API role."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, create_engine, text

from opsmind.domain.access import Role
from opsmind.security import hash_password


def create_tenant(url: str, slug: str, name: str, services: Sequence[str]) -> None:
    """Create a tenant, or add services to an existing one."""
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO opsmind.tenants (slug, name) VALUES (:slug, :name) "
                    "ON CONFLICT (slug) DO NOTHING"
                ),
                {"slug": slug, "name": name},
            )
            for service in services:
                connection.execute(
                    text(
                        "INSERT INTO opsmind.services (tenant_id, name) "
                        "SELECT id, :service FROM opsmind.tenants WHERE slug = :slug "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"slug": slug, "service": service},
                )
    finally:
        engine.dispose()


def create_user(url: str, email: str, password: str, tenant: str, roles: Sequence[Role]) -> None:
    """Create an account. Raises ValueError if it exists or the tenant does not."""
    password_hash = hash_password(password)
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            tenant_id = connection.scalar(
                text("SELECT id FROM opsmind.tenants WHERE slug = :slug"), {"slug": tenant}
            )
            if tenant_id is None:
                raise ValueError(f"there is no tenant named {tenant}")
            user_id = connection.scalar(
                text(
                    "INSERT INTO opsmind.users (email, password_hash) VALUES (:email, :hash) "
                    "ON CONFLICT DO NOTHING RETURNING id"
                ),
                {"email": email.strip().lower(), "hash": password_hash},
            )
            if user_id is None:
                raise ValueError("an account with this email already exists")
            for role in set(roles):
                connection.execute(
                    text(
                        "INSERT INTO opsmind.memberships (tenant_id, user_id, role) "
                        "VALUES (:tenant, :user, :role)"
                    ),
                    {"tenant": tenant_id, "user": user_id, "role": role.value},
                )
    finally:
        engine.dispose()


def seed_snapshots(url: str, tenant: str, folder: Path) -> None:
    """Load every dataset once. A stored version is never changed."""
    files = sorted(folder.glob("*.json"))
    if not files:
        raise ValueError(f"no datasets in {folder}")
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            tenant_id = connection.scalar(
                text("SELECT id FROM opsmind.tenants WHERE slug = :slug"), {"slug": tenant}
            )
            if tenant_id is None:
                raise ValueError(f"there is no tenant named {tenant}")
            for file in files:
                _seed_one(connection, tenant_id, json.loads(file.read_text(encoding="utf-8")))
    finally:
        engine.dispose()


def _seed_one(connection: Connection, tenant_id: Any, data: dict[str, Any]) -> None:
    known = connection.scalar(
        text(
            "SELECT fingerprint FROM opsmind.snapshots "
            "WHERE tenant_id = :tenant AND code = :code AND version = :version"
        ),
        {"tenant": tenant_id, "code": data["code"], "version": data["version"]},
    )
    if known == data["fingerprint"]:
        return
    if known is not None:
        raise ValueError(f"{data['code']} changed without a new version number")
    snapshot_id = connection.scalar(
        text(
            "INSERT INTO opsmind.snapshots (tenant_id, code, version, fingerprint, seed, clock, "
            "service, reported_symptoms, window_start, window_end, topology, units, gaps) VALUES "
            "(:tenant, :code, :version, :fingerprint, :seed, :clock, :service, "
            ":reported_symptoms, :window_start, :window_end, CAST(:topology AS jsonb), "
            "CAST(:units AS jsonb), CAST(:gaps AS jsonb)) RETURNING id"
        ),
        {
            **data,
            "tenant": tenant_id,
            **{key: json.dumps(data[key]) for key in ("topology", "units", "gaps")},
        },
    )
    scope = {"tenant": tenant_id, "snapshot": snapshot_id}
    connection.execute(
        text(
            "INSERT INTO opsmind.services (tenant_id, name) VALUES (:tenant, :name) "
            "ON CONFLICT DO NOTHING"
        ),
        [{"tenant": tenant_id, "name": name} for name in data["topology"]],
    )
    # One statement for thousands of rows. Sending them one by one takes many times longer.
    connection.execute(
        text(
            "INSERT INTO opsmind.snapshot_logs SELECT :tenant, :snapshot, r.* "
            "FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(id text, service text, "
            "at timestamptz, ingested_at timestamptz, level text, error_code text, "
            "revision text, message text)"
        ),
        {**scope, "rows": json.dumps(data["logs"])},
    )
    connection.execute(
        text(
            "INSERT INTO opsmind.snapshot_metrics SELECT :tenant, :snapshot, r ->> 0, r ->> 1, "
            "CAST(r ->> 2 AS timestamptz), CAST(r ->> 3 AS double precision) "
            "FROM jsonb_array_elements(CAST(:rows AS jsonb)) AS r"
        ),
        {**scope, "rows": json.dumps(data["metrics"])},
    )
    connection.execute(
        text(
            "INSERT INTO opsmind.snapshot_changes VALUES (:tenant, :snapshot, :id, :service, "
            ":kind, :revision, :started_at, :finished_at, :summary, CAST(:diff AS jsonb))"
        ),
        [{**scope, **change, "diff": json.dumps(change["diff"])} for change in data["changes"]],
    )
