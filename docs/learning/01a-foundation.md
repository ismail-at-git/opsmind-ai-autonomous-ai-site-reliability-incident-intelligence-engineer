# Learning note 1a: settings and doctor

## What they do

`settings.py` turns environment variables into one typed, read-only object. `doctor.py` reports whether the machine is ready.

**Why Pydantic Settings instead of `os.environ`?** Direct lookups spread strings through the code and fail late. Typed settings fail at startup and name the bad field.

## Walkthrough

1. `OPSMIND_DATABASE_URL=mysql://app:password@host/db` is set.
2. `load_settings()` rejects it because the prefix is wrong.
3. The caller sees `OPSMIND_DATABASE_URL: Value error, must start with postgresql+psycopg://`. The password is not shown.

## Internals that matter

- `SecretStr` masks a valid secret when it is printed.
- `SecretStr` alone does not make error messages safe, so `load_settings()` builds its own message without input values.
- The new error is raised outside the `except` block. Otherwise Python would attach the original error to it.
- `doctor` separates **missing** (not installed) from **unavailable** (installed but not responding), because the fixes differ.

## Limits

- Code can still leak a secret by calling `get_secret_value()` and logging the result.
- `doctor` proves that a tool responds, not that the application works.

## Failure and recovery

Docker Desktop is installed but not started. `doctor` reports `Docker engine` as unavailable. Start Docker Desktop and run it again.

## Interview questions

**Why validate configuration at startup?**
A clear failure before serving traffic is easier to diagnose than an error halfway through an investigation.

**Why commit a lockfile when `pyproject.toml` already lists dependencies?**
`pyproject.toml` gives acceptable ranges. `uv.lock` records exact versions and hashes, so another machine installs the same packages.
