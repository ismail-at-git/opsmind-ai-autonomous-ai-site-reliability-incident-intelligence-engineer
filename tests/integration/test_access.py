import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from conftest import ORIGIN, PASSWORD, MigratedDatabase, NewPerson
from opsmind.domain.access import Role

TENANT_TABLES = [
    "services",
    "incidents",
    "runs",
    "jobs",
    "run_events",
    "idempotency_keys",
    "snapshots",
    "snapshot_logs",
    "snapshot_metrics",
    "snapshot_changes",
    "capabilities",
    "evidence",
    "documents",
    "library_indexes",
    "passages",
    "model_calls",
    "hypotheses",
    "claims",
    "reports",
    "proposals",
    "decisions",
    "receipts",
    "overlays",
    "episodes",
]


def test_signing_in_and_out(new_person: NewPerson) -> None:
    person = new_person()
    cookie = next(iter(person.client.cookies.jar))
    assert cookie.has_nonstandard_attr("HttpOnly")
    assert person.get("/session").json()["email"] == person.email

    token = person.client.cookies["opsmind_session"]
    headers = {**ORIGIN, "X-CSRF-Token": person.csrf}
    assert person.client.delete("/api/v1/session", headers=headers).status_code == 204

    # A copy of the old cookie must be useless too.
    person.client.cookies.set("opsmind_session", token)
    assert person.get("/session").status_code == 401


def test_wrong_password_and_unknown_account_look_the_same(new_person: NewPerson) -> None:
    person = new_person()
    answers = []
    for email in (person.email, "nobody@example.test"):
        response = person.client.post(
            "/api/v1/session", json={"email": email, "password": "wrong"}, headers=ORIGIN
        )
        answers.append((response.status_code, response.json()["error"]["code"]))

    assert answers == [(401, "bad_credentials")] * 2


def test_repeated_failures_block_even_the_right_password(new_person: NewPerson) -> None:
    person = new_person()
    for _ in range(10):
        person.client.post(
            "/api/v1/session", json={"email": person.email, "password": "wrong"}, headers=ORIGIN
        )

    response = person.client.post(
        "/api/v1/session", json={"email": person.email, "password": PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 429
    assert response.headers["retry-after"] == "900"


def test_changes_need_the_csrf_token_and_our_origin(new_person: NewPerson) -> None:
    person = new_person()
    body = person.incident()
    good = {**ORIGIN, "X-CSRF-Token": person.csrf, "Idempotency-Key": "abcdefgh"}

    def send(**changes: str) -> str:
        response = person.client.post("/api/v1/incidents", json=body, headers={**good, **changes})
        return str(response.json()["error"]["code"])

    assert send(**{"X-CSRF-Token": "wrong"}) == "bad_csrf_token"
    assert send(Origin="https://evil.example") == "bad_origin"
    assert person.get("/incidents").json()["items"] == []


def test_viewer_and_admin_cannot_create(new_person: NewPerson) -> None:
    for role in (Role.VIEWER, Role.ADMIN):
        person = new_person(role)
        assert person.post("/incidents", person.incident()).status_code == 403
        assert person.get("/incidents").status_code == 200


def test_losing_a_role_works_immediately(new_person: NewPerson, database: MigratedDatabase) -> None:
    person = new_person()
    engine = create_engine(database.owner_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM opsmind.memberships WHERE user_id = "
                "(SELECT id FROM opsmind.users WHERE email = :email)"
            ),
            {"email": person.email},
        )
    engine.dispose()

    assert person.get("/incidents").status_code == 401


def test_another_tenant_cannot_reach_anything(new_person: NewPerson) -> None:
    owner, stranger = new_person(), new_person()
    run = owner.new_run()
    incident = owner.get(f"/runs/{run}").json()["incident_id"]
    paths = [
        f"/incidents/{incident}",
        f"/incidents/{incident}/runs",
        f"/runs/{run}",
        f"/runs/{run}/events",
    ]

    for path in paths:
        assert owner.get(path).status_code == 200
        assert stranger.get(path).status_code == 404
    assert stranger.post(f"/runs/{run}/cancel").status_code == 404
    kind = {"kind": "queue_diagnostic"}
    assert stranger.post(f"/incidents/{incident}/runs", kind).status_code == 404
    borrowed = stranger.incident(service_id=owner.services[0]["id"])
    assert stranger.post("/incidents", borrowed).status_code == 404
    assert stranger.get("/incidents").json()["items"] == []


@pytest.mark.parametrize("role", ["app", "worker"])
def test_database_hides_rows_without_a_tenant(
    role: str, new_person: NewPerson, database: MigratedDatabase
) -> None:
    person = new_person()
    person.new_run()
    # One connection, so the second transaction reuses the one that had a tenant.
    engine = create_engine(getattr(database, f"{role}_url"), pool_size=1, max_overflow=0)
    count = text("SELECT count(*) FROM opsmind.incidents")
    owner = create_engine(database.owner_url)
    with owner.connect() as connection:
        tenant = connection.scalar(
            text("SELECT id FROM opsmind.tenants WHERE slug = :slug"), {"slug": person.tenant}
        )
        assert (connection.scalar(count) or 0) > 1  # other tenants have incidents as well
    owner.dispose()

    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('opsmind.tenant_id', :id, true)"), {"id": str(tenant)}
        )
        assert connection.scalar(count) == 1
    with engine.begin() as connection:
        assert connection.scalar(count) == 0
    engine.dispose()


def test_every_tenant_table_is_protected(database: MigratedDatabase) -> None:
    engine = create_engine(database.owner_url)
    with engine.connect() as connection:
        protected = connection.scalars(
            text(
                "SELECT DISTINCT c.relname FROM pg_class c JOIN pg_policy p ON p.polrelid = c.oid "
                "WHERE c.relrowsecurity AND c.relnamespace = 'opsmind'::regnamespace"
            )
        ).all()
    engine.dispose()

    assert sorted(protected) == sorted(TENANT_TABLES)


def test_foreign_keys_refuse_another_tenants_service(
    new_person: NewPerson, database: MigratedDatabase
) -> None:
    first, second = new_person(), new_person()
    engine = create_engine(database.owner_url)  # the owner bypasses row-level security
    with engine.connect() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                "INSERT INTO opsmind.incidents (tenant_id, service_id, title, description, "
                "environment, reported_severity, window_start, window_end, created_by) "
                "SELECT t.id, :service, 'x', 'x', 'simulation', 'sev1', now(), "
                "now() + interval '1 hour', u.id FROM opsmind.tenants t, opsmind.users u "
                "WHERE t.slug = :slug AND u.email = :email"
            ),
            {
                "service": first.services[0]["id"],
                "slug": second.tenant,
                "email": second.email,
            },
        )
    engine.dispose()


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("app", "SELECT * FROM opsmind.audit_events"),
        ("app", "DELETE FROM opsmind.audit_events"),
        ("app", "UPDATE opsmind.run_events SET summary = 'x'"),
        ("app", "SELECT * FROM opsmind.claim_job('x', 30)"),
        ("worker", "SELECT * FROM opsmind.users"),
        ("worker", "UPDATE opsmind.evidence SET status = 'ok'"),
        ("app", "INSERT INTO opsmind.evidence SELECT * FROM opsmind.evidence"),
        ("app", "SELECT * FROM opsmind.capabilities"),
        ("reader", "SELECT * FROM opsmind.capabilities"),
        ("reader", "SELECT * FROM opsmind.incidents"),
        ("worker", "SELECT * FROM opsmind.sessions"),
        ("worker", "INSERT INTO opsmind.audit_events (action, outcome) VALUES ('x', 'x')"),
    ],
)
def test_roles_have_only_what_they_need(
    role: str, statement: str, database: MigratedDatabase
) -> None:
    engine: Engine = create_engine(getattr(database, f"{role}_url"))
    with engine.connect() as connection, pytest.raises(ProgrammingError) as caught:
        connection.execute(text(statement))
    engine.dispose()

    assert getattr(caught.value.orig, "sqlstate", None) == "42501"
