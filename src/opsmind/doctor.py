"""Read-only checks of the local machine. Nothing here installs, starts or changes anything."""

import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from opsmind.settings import SettingsError, load_settings

COMMAND_TIMEOUT_SECONDS = 10
MINIMUM_FREE_DISK_GB = 20


class Status(StrEnum):
    OK = "ok"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    INVALID = "invalid"


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str


@dataclass(frozen=True)
class CommandResult:
    succeeded: bool
    output: str


Runner = Callable[[Sequence[str]], CommandResult | None]


def run_command(command: Sequence[str]) -> CommandResult | None:
    """Run a fixed command. Returns None when the executable is not installed."""
    executable = shutil.which(command[0])
    if executable is None:
        return None
    try:
        # The commands are constants in this module and no shell is involved.
        completed = subprocess.run(  # noqa: S603
            [executable, *command[1:]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(False, f"no response within {COMMAND_TIMEOUT_SECONDS}s")
    except OSError:
        return CommandResult(False, "could not be started")
    lines = completed.stdout.strip().splitlines()
    return CommandResult(completed.returncode == 0, lines[0] if lines else "")


def check_python(version: tuple[int, int]) -> Check:
    found = f"{version[0]}.{version[1]}"
    if version == (3, 12):
        return Check("Python", Status.OK, found)
    return Check("Python", Status.INVALID, f"found {found}, need 3.12")


def check_command(name: str, command: Sequence[str], hint: str, run: Runner) -> Check:
    result = run(command)
    if result is None:
        return Check(name, Status.MISSING, hint)
    if not result.succeeded:
        return Check(name, Status.UNAVAILABLE, result.output or hint)
    return Check(name, Status.OK, result.output)


def check_disk(free_bytes: int) -> Check:
    free_gb = free_bytes // 1024**3
    if free_gb >= MINIMUM_FREE_DISK_GB:
        return Check("Disk", Status.OK, f"{free_gb} GB free")
    return Check("Disk", Status.INVALID, f"{free_gb} GB free, need {MINIMUM_FREE_DISK_GB} GB")


def check_settings(env_file: Path | None) -> Check:
    try:
        settings = load_settings(env_file)
    except SettingsError as error:
        return Check("Settings", Status.INVALID, str(error))
    return Check("Settings", Status.OK, f"environment={settings.env}")


def run_checks(run: Runner = run_command, env_file: Path | None = Path(".env")) -> list[Check]:
    return [
        check_python((sys.version_info.major, sys.version_info.minor)),
        check_settings(env_file),
        check_disk(shutil.disk_usage(Path.cwd()).free),
        check_command("Git", ["git", "--version"], "install Git", run),
        check_command("uv", ["uv", "--version"], "install uv", run),
        check_command(
            "Docker engine",
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            "install Docker Desktop and start it",
            run,
        ),
        check_command(
            "Docker Compose",
            ["docker", "compose", "version", "--short"],
            "included with Docker Desktop",
            run,
        ),
        check_command("Node.js", ["node", "--version"], "install Node.js 24 LTS", run),
    ]
