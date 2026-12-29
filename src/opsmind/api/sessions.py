"""Sign-in, sign-out and the checks every protected route uses."""

import asyncio
import hmac
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from opsmind.api.errors import ApiError, request_id
from opsmind.domain.access import Actor, Role
from opsmind.persistence import accounts
from opsmind.persistence.database import Database
from opsmind.security import MAXIMUM_PASSWORD_LENGTH, csrf_token, digest, new_token, verify_password

COOKIE = "opsmind_session"
SESSION_LIFETIME = timedelta(hours=8)
MAX_ACCOUNT_FAILURES = 10
# Higher, because everyone on this computer shares one address behind Docker.
MAX_ADDRESS_FAILURES = 50
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Each check uses 64 MB of memory, so only a few run at once.
_password_checks = asyncio.Semaphore(2)


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


DatabaseDep = Annotated[Database, Depends(get_database)]


def check_origin(request: Request) -> None:
    """Browsers send Origin with every cross-site POST, and a page cannot forge it."""
    expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
    if request.headers.get("origin") != expected:
        raise ApiError(403, "bad_origin", "This request did not come from the OpsMind page.")


async def current_actor(request: Request, database: DatabaseDep) -> Actor:
    token = request.cookies.get(COOKIE)
    actor = None
    if token:
        async with database.identity() as connection:
            actor = await accounts.find_actor(connection, digest(token))
    if token is None or actor is None:
        raise ApiError(401, "not_signed_in", "Sign in to continue.")
    if request.method in UNSAFE_METHODS:
        check_origin(request)
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), csrf_token(token).encode()):
            raise ApiError(403, "bad_csrf_token", "Reload the page and try again.")
    return actor


ActorDep = Annotated[Actor, Depends(current_actor)]


def require(role: Role) -> Callable[[Actor], Awaitable[Actor]]:
    async def check(actor: ActorDep) -> Actor:
        if not actor.has(role):
            raise ApiError(403, "forbidden", f"This needs the {role.value} role.")
        return actor

    return check


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=MAXIMUM_PASSWORD_LENGTH)
    # Needed only by people who belong to several tenants.
    tenant: str | None = Field(default=None, max_length=50)


class SessionResponse(BaseModel):
    user_id: UUID
    email: str
    tenant: str
    roles: list[Role]
    csrf_token: str


def _describe(actor: Actor, token: str) -> SessionResponse:
    return SessionResponse(
        user_id=actor.user_id,
        email=actor.email,
        tenant=actor.tenant_name,
        roles=sorted(actor.roles),
        csrf_token=csrf_token(token),
    )


router = APIRouter(prefix="/api/v1/session", tags=["session"])


@router.post("", dependencies=[Depends(check_origin)])
async def login(
    body: LoginRequest, request: Request, response: Response, database: DatabaseDep
) -> SessionResponse:
    email = body.email.strip().lower()
    address = request.client.host if request.client else "unknown"
    subjects = [digest(f"email:{email}"), digest(f"address:{address}")]
    async with database.identity() as connection:
        account, address_total = [
            await accounts.count_failures(connection, subject) for subject in subjects
        ]
        if account >= MAX_ACCOUNT_FAILURES or address_total >= MAX_ADDRESS_FAILURES:
            raise ApiError(
                429,
                "too_many_attempts",
                "Too many failed sign-ins. Try again in 15 minutes.",
                {"Retry-After": "900"},
            )
        found = await accounts.find_login(connection, email)
    async with _password_checks:
        correct = await asyncio.to_thread(
            verify_password, found[1] if found else None, body.password
        )
    tenants = found[2] if found and correct else []
    if not found or not tenants:
        async with database.identity() as connection:
            await accounts.record_failures(connection, subjects)
            await accounts.audit(connection, "login", "denied", request_id=request_id(request))
        raise ApiError(401, "bad_credentials", "The email or password is not correct.")
    if body.tenant is not None:
        tenants = [tenant for tenant in tenants if tenant[1] == body.tenant]
    if len(tenants) != 1:
        raise ApiError(409, "choose_tenant", "Enter one of the organisations you belong to.")
    token = new_token()
    async with database.identity() as connection:
        await accounts.create_session(
            connection, digest(token), found[0], tenants[0][0], SESSION_LIFETIME
        )
        actor = await accounts.find_actor(connection, digest(token))
        if actor is None:
            raise ApiError(401, "bad_credentials", "The email or password is not correct.")
        await accounts.audit(
            connection, "login", "allowed", request_id=request_id(request), actor=actor
        )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="strict",
        secure=request.app.state.secure_cookies,
    )
    return _describe(actor, token)


@router.get("")
async def me(request: Request, actor: ActorDep) -> SessionResponse:
    return _describe(actor, request.cookies[COOKIE])


@router.delete("", status_code=204)
async def logout(
    request: Request, response: Response, actor: ActorDep, database: DatabaseDep
) -> None:
    async with database.identity() as connection:
        await accounts.revoke_session(connection, actor.session_id)
        await accounts.audit(
            connection, "logout", "allowed", request_id=request_id(request), actor=actor
        )
    response.delete_cookie(COOKIE)
