"""Password hashing and session tokens."""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MINIMUM_PASSWORD_LENGTH = 12
MAXIMUM_PASSWORD_LENGTH = 200

_hasher = PasswordHasher()
# Checked for unknown accounts, so both cases take a similar time.
_unknown_account_hash = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    if not MINIMUM_PASSWORD_LENGTH <= len(password) <= MAXIMUM_PASSWORD_LENGTH:
        raise ValueError(
            f"password must have {MINIMUM_PASSWORD_LENGTH} to {MAXIMUM_PASSWORD_LENGTH} characters"
        )
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        _hasher.verify(stored_hash or _unknown_account_hash, password)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest(value: str) -> bytes:
    """The database stores only this, so a leaked table cannot be used to sign in."""
    return hashlib.sha256(value.encode()).digest()


def csrf_token(session_token: str) -> str:
    return hmac.new(session_token.encode(), b"opsmind-csrf", hashlib.sha256).hexdigest()
