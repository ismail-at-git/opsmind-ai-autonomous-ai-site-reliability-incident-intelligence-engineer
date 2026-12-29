from uuid import uuid4

import pytest

from opsmind.domain.access import Actor, Role
from opsmind.domain.runs import RunStatus, sources_of
from opsmind.security import csrf_token, hash_password, verify_password


def test_finished_runs_never_change_again() -> None:
    finished = {state for state in RunStatus if state.finished}

    assert finished == {
        RunStatus.COMPLETED,
        RunStatus.PARTIAL,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    }
    assert not any(state.value in sources_of(target) for state in finished for target in RunStatus)
    assert sources_of(RunStatus.COMPLETED) == ["running"]


def test_admin_does_not_imply_other_roles() -> None:
    admin = Actor(uuid4(), "a@example.test", uuid4(), "T", uuid4(), frozenset({Role.ADMIN}))

    assert admin.has(Role.ADMIN)
    assert not admin.has(Role.APPROVER)
    assert not admin.has(Role.INVESTIGATOR)


def test_passwords() -> None:
    stored = hash_password("correct horse battery")

    assert "correct" not in stored
    assert verify_password(stored, "correct horse battery")
    assert not verify_password(stored, "wrong")
    assert not verify_password(None, "correct horse battery")
    with pytest.raises(ValueError, match="12 to 200"):
        hash_password("short")


def test_csrf_token_depends_on_the_session() -> None:
    assert csrf_token("a") != csrf_token("b")
