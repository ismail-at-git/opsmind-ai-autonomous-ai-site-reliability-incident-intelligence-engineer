"""Users, sessions, sign-in limits and the audit trail."""

from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.access import Actor, Role

FAILURE_WINDOW = timedelta(minutes=15)


async def find_login(
    connection: AsyncConnection, email: str
) -> tuple[UUID, str, list[tuple[UUID, str]]] | None:
    """Return the user, password hash and tenants of an enabled account."""
    user = (
        await connection.execute(
            text(
                "SELECT id, password_hash FROM opsmind.users "
                "WHERE email = :email AND disabled_at IS NULL"
            ),
            {"email": email},
        )
    ).one_or_none()
    if user is None:
        return None
    tenants = await connection.execute(
        text(
            "SELECT DISTINCT t.id, t.slug FROM opsmind.memberships m "
            "JOIN opsmind.tenants t ON t.id = m.tenant_id WHERE m.user_id = :user ORDER BY t.slug"
        ),
        {"user": user.id},
    )
    return user.id, user.password_hash, [(row.id, row.slug) for row in tenants]


async def create_session(
    connection: AsyncConnection,
    token_hash: bytes,
    user_id: UUID,
    tenant_id: UUID,
    lifetime: timedelta,
) -> None:
    await connection.execute(
        text(
            "INSERT INTO opsmind.sessions (token_hash, user_id, tenant_id, expires_at) "
            "VALUES (:hash, :user, :tenant, now() + :lifetime)"
        ),
        {"hash": token_hash, "user": user_id, "tenant": tenant_id, "lifetime": lifetime},
    )


async def find_actor(connection: AsyncConnection, token_hash: bytes) -> Actor | None:
    """Read current roles on every request, so removing access works immediately."""
    row = (
        await connection.execute(
            text(
                "SELECT s.id AS session_id, u.id AS user_id, u.email, t.id AS tenant_id, "
                "t.name AS tenant_name, array_agg(m.role) AS roles "
                "FROM opsmind.sessions s "
                "JOIN opsmind.users u ON u.id = s.user_id AND u.disabled_at IS NULL "
                "JOIN opsmind.tenants t ON t.id = s.tenant_id "
                "JOIN opsmind.memberships m ON m.user_id = u.id AND m.tenant_id = t.id "
                "WHERE s.token_hash = :hash AND s.revoked_at IS NULL AND s.expires_at > now() "
                "GROUP BY s.id, u.id, t.id"
            ),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return Actor(
        user_id=row.user_id,
        email=row.email,
        tenant_id=row.tenant_id,
        tenant_name=row.tenant_name,
        session_id=row.session_id,
        roles=frozenset(Role(role) for role in row.roles),
    )


async def revoke_session(connection: AsyncConnection, session_id: UUID) -> None:
    await connection.execute(
        text("UPDATE opsmind.sessions SET revoked_at = now() WHERE id = :id"), {"id": session_id}
    )


async def count_failures(connection: AsyncConnection, subject: bytes) -> int:
    """Recent failures for one account or network address. Older rows are removed."""
    await connection.execute(
        text("DELETE FROM opsmind.login_failures WHERE at < now() - :window"),
        {"window": FAILURE_WINDOW},
    )
    count = await connection.scalar(
        text("SELECT count(*) FROM opsmind.login_failures WHERE subject_hash = :subject"),
        {"subject": subject},
    )
    return int(count or 0)


async def record_failures(connection: AsyncConnection, subjects: Sequence[bytes]) -> None:
    await connection.execute(
        text("INSERT INTO opsmind.login_failures (subject_hash) SELECT unnest(:subjects)"),
        {"subjects": list(subjects)},
    )


async def audit(
    connection: AsyncConnection,
    action: str,
    outcome: str,
    *,
    request_id: str,
    actor: Actor | None = None,
    resource_id: UUID | None = None,
) -> None:
    await connection.execute(
        text(
            "INSERT INTO opsmind.audit_events "
            "(tenant_id, actor_id, action, resource_id, outcome, request_id) "
            "VALUES (:tenant, :actor, :action, :resource, :outcome, :request)"
        ),
        {
            "tenant": actor.tenant_id if actor else None,
            "actor": actor.user_id if actor else None,
            "action": action,
            "resource": resource_id,
            "outcome": outcome,
            "request": request_id,
        },
    )
