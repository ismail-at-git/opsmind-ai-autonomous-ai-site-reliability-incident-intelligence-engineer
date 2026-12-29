"""Expected failures. Each has a stable code and a message that is safe to show a user."""


class DomainError(Exception):
    code = "error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    """Also used for another tenant's data, so its existence is not revealed."""

    code = "not_found"


class ConflictError(DomainError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LeaseLostError(Exception):
    """Another worker owns this job now, so this one must stop writing."""
