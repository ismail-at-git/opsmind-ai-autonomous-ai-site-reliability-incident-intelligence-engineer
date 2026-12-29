"""Command-line entry point. Commands are added when the feature behind them exists."""

import argparse
import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import UUID

from pydantic import SecretStr

from opsmind.doctor import Status, run_checks
from opsmind.domain.access import Role
from opsmind.env_file import complete_env_file
from opsmind.logs import configure
from opsmind.settings import Environment, SettingsError, load_settings


def doctor() -> int:
    checks = run_checks()
    for check in checks:
        print(f"[{check.status:<11}] {check.name:<15} {check.detail}")
    problems = [check.name for check in checks if check.status is not Status.OK]
    if problems:
        print(f"\nNot ready: {', '.join(problems)}")
        return 1
    print("\nAll checks passed.")
    return 0


def init_env() -> int:
    added = complete_env_file(Path(".env"))
    if added:
        print(f"Added random passwords to .env: {', '.join(added)}")
    else:
        print(".env already has every password. Nothing was changed.")
    return 0


def _required(value: SecretStr | None, name: str) -> str:
    if value is None:
        raise SettingsError(f"{name}: required for this command")
    return value.get_secret_value()


def migrate() -> int:
    # Imported here so that `doctor` works without loading the database driver.
    from sqlalchemy.exc import SQLAlchemyError

    from opsmind.persistence.migrations import MigrationsNotFoundError, upgrade

    url = _required(load_settings().migration_database_url, "OPSMIND_MIGRATION_DATABASE_URL")
    try:
        revision = upgrade(url)
    except (SQLAlchemyError, MigrationsNotFoundError) as error:
        print(f"Migration failed, nothing was changed: {error}", file=sys.stderr)
        return 1
    print(f"Database schema is at revision {revision}.")
    return 0


def serve() -> int:
    import uvicorn

    from opsmind.api.app import create_database_app
    from opsmind.api.capabilities import ai_status, prices
    from opsmind.api.web import add_web
    from opsmind.persistence.migrations import MigrationsNotFoundError, head_revision

    settings = load_settings()
    url = _required(settings.database_url, "OPSMIND_DATABASE_URL")
    try:
        app = create_database_app(
            url,
            head_revision(),
            secure_cookies=settings.env is Environment.SHARED,
            ai=ai_status(settings),
            prices=prices(settings),
        )
        if settings.web_directory is not None:
            add_web(app, settings.web_directory)
    except (MigrationsNotFoundError, FileNotFoundError) as error:
        print(f"Cannot start: {error}", file=sys.stderr)
        return 1
    configure(settings.log_level)
    uvicorn.run(
        app,
        log_config=None,  # use our format
        access_log=False,  # the request guard writes one line without the address
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
        server_header=False,
        timeout_graceful_shutdown=5,
    )
    return 0


def worker() -> int:
    import asyncio

    from opsmind.models.select import create_gateway
    from opsmind.worker.main import work

    settings = load_settings()
    url = _required(settings.worker_database_url, "OPSMIND_WORKER_DATABASE_URL")
    configure(settings.log_level)
    reader = _required(settings.reader_database_url, "OPSMIND_READER_DATABASE_URL")
    asyncio.run(
        work(
            url,
            reader,
            settings.worker_lease_seconds,
            settings.models_directory,
            create_gateway(settings),
        )
    )
    return 0


def _read_password() -> str:
    """Ask twice at a terminal, or read one line when input is piped in."""
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Password (12 characters or more): ")
    if getpass.getpass("Repeat the password: ") != password:
        raise ValueError("the passwords do not match")
    return password


def _administer(change: Callable[[str], None], success: str) -> int:
    from sqlalchemy.exc import SQLAlchemyError

    url = _required(load_settings().migration_database_url, "OPSMIND_MIGRATION_DATABASE_URL")
    try:
        change(url)
    except (ValueError, SQLAlchemyError) as error:
        print(f"Nothing was changed: {error}", file=sys.stderr)
        return 1
    print(success)
    return 0


def create_tenant(options: argparse.Namespace) -> int:
    from opsmind import administration

    return _administer(
        lambda url: administration.create_tenant(
            url, options.slug, options.name or options.slug, options.service
        ),
        f"Tenant {options.slug} is ready.",
    )


def create_user(options: argparse.Namespace) -> int:
    from opsmind import administration

    return _administer(
        lambda url: administration.create_user(
            url, options.email, _read_password(), options.tenant, options.role
        ),
        f"Created {options.email}.",
    )


def seed(options: argparse.Namespace) -> int:
    from opsmind import administration

    folder = Path("fixtures/snapshots")
    return _administer(
        lambda url: administration.seed_snapshots(url, options.tenant, folder),
        f"The synthetic datasets are ready for tenant {options.tenant}.",
    )


def fetch_models() -> int:
    from opsmind.retrieval.encoders import LocalModels, ModelsMissing, fetch

    directory = load_settings().models_directory
    if directory is None:
        raise SettingsError("OPSMIND_MODELS_DIRECTORY: required for this command")
    print("Downloading the document search models (about 180 MB the first time) ...")
    try:
        fetch(directory)
        models = LocalModels(directory)
        models.encoder().encode(["check"])
        models.reranker().score("check", ["check"])
    except (ModelsMissing, OSError) as error:
        print(f"The models are not usable: {error}", file=sys.stderr)
        return 1
    print("Both models are downloaded, verified and working.")
    return 0


def ingest(options: argparse.Namespace) -> int:
    from opsmind.retrieval.encoders import ModelsMissing, SentenceEncoder
    from opsmind.retrieval.ingest import ingest as build

    try:
        encoder = SentenceEncoder(load_settings().models_directory)
    except ModelsMissing as error:
        print(f"Nothing was changed: {error}. Run fetch-models first.", file=sys.stderr)
        return 1

    def change(url: str) -> None:
        result = build(url, options.tenant, Path("fixtures/runbooks"), encoder)
        state = "Indexed" if result.changed else "Already up to date:"
        print(f"{state} {result.documents} runbooks as {result.passages} passages.")
        if result.truncated:
            print(f"Warning: {result.truncated} passages are longer than the model can read.")

    return _administer(change, f"The runbook library is ready for tenant {options.tenant}.")


def check_ai() -> int:
    import asyncio

    from opsmind.models.check import check

    return asyncio.run(check(load_settings()))


def schema() -> int:
    """For tools outside the app that read exports."""
    import json

    from opsmind.domain.export import RunExport

    print(json.dumps(RunExport.model_json_schema(), indent=1))
    return 0


def export(options: argparse.Namespace) -> int:
    """Runs inside the api container, with the same limited database role as the API."""
    import asyncio

    from sqlalchemy import text

    from opsmind.api.capabilities import prices
    from opsmind.domain.errors import NotFoundError
    from opsmind.persistence.database import Database
    from opsmind.persistence.exports import export_run
    from opsmind.persistence.readiness import create_runtime_engine

    settings = load_settings()
    url = _required(settings.database_url, "OPSMIND_DATABASE_URL")

    async def read() -> str:
        engine = create_runtime_engine(url)
        database = Database(engine)
        try:
            async with database.identity() as connection:
                tenant = await connection.scalar(
                    text("SELECT id FROM opsmind.tenants WHERE slug = :slug"),
                    {"slug": options.tenant},
                )
            if tenant is None:
                raise NotFoundError("Tenant not found.")
            async with database.tenant(tenant) as connection:
                result = await export_run(connection, options.run_id, prices(settings))
            return result.model_dump_json(indent=1)
        finally:
            await engine.dispose()

    try:
        print(asyncio.run(read()))
    except NotFoundError as error:
        print(error.message, file=sys.stderr)
        return 1
    return 0


COMMANDS: dict[str, tuple[Callable[[], int], str]] = {
    "doctor": (doctor, "check local prerequisites without changing anything"),
    "init-env": (init_env, "add missing random database passwords to .env"),
    "migrate": (migrate, "upgrade the database schema (used inside the container)"),
    "serve": (serve, "run the API (used inside the container)"),
    "worker": (worker, "run queued jobs (used inside the container)"),
    "fetch-models": (fetch_models, "download the document search models"),
    "schema": (schema, "print the JSON schema of an exported run"),
    "check-ai": (check_ai, "ask the configured AI model one small question"),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsmind")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (function, description) in COMMANDS.items():
        commands.add_parser(name, help=description).set_defaults(
            run=lambda _, function=function: function()
        )
    tenant = commands.add_parser("create-tenant", help="create a tenant or add services to it")
    tenant.add_argument("--slug", required=True)
    tenant.add_argument("--name")
    tenant.add_argument("--service", action="append", default=[])
    tenant.set_defaults(run=create_tenant)
    data = commands.add_parser("seed", help="load the synthetic incident datasets")
    data.add_argument("--tenant", required=True)
    data.set_defaults(run=seed)
    library = commands.add_parser("ingest", help="index the runbooks for a tenant")
    library.add_argument("--tenant", required=True)
    library.set_defaults(run=ingest)
    record = commands.add_parser("export", help="print everything recorded about one run")
    record.add_argument("--tenant", required=True)
    record.add_argument("--run", dest="run_id", required=True, type=UUID)
    record.set_defaults(run=export)
    user = commands.add_parser("create-user", help="create an account; asks for its password")
    user.add_argument("--email", required=True)
    user.add_argument("--tenant", required=True)
    user.add_argument("--role", action="append", required=True, type=Role, choices=list(Role))
    user.set_defaults(run=create_user)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    try:
        return int(options.run(options))
    except SettingsError as error:
        print(f"Invalid configuration: {error}", file=sys.stderr)
        return 2
