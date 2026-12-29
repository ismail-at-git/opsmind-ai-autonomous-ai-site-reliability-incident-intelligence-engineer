"""Creates or completes the local .env file with random database passwords."""

import secrets
from pathlib import Path

PASSWORD_NAMES = (
    "OPSMIND_DB_SUPERUSER_PASSWORD",
    "OPSMIND_DB_OWNER_PASSWORD",
    "OPSMIND_DB_APP_PASSWORD",
    "OPSMIND_DB_WORKER_PASSWORD",
    "OPSMIND_DB_READER_PASSWORD",
)


def complete_env_file(path: Path) -> list[str]:
    """Add missing passwords and return their names. Existing lines are never changed."""
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    present = {
        name.strip()
        for name, separator, value in (line.partition("=") for line in existing.splitlines())
        if separator and value.strip()
    }
    missing = [name for name in PASSWORD_NAMES if name not in present]
    if not missing:
        return []
    header = "" if existing else "# Created by `python -m opsmind init-env`. Never commit this.\n"
    gap = "\n" if existing and not existing.endswith("\n") else ""
    # Hexadecimal needs no escaping inside a database URL.
    lines = "".join(f"{name}={secrets.token_hex(24)}\n" for name in missing)
    with path.open("a", encoding="utf-8", newline="\n") as file:
        path.chmod(0o600)
        file.write(gap + header + lines)
    return missing
