"""Who is asking, and what they may do."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    VIEWER = "viewer"
    INVESTIGATOR = "investigator"
    APPROVER = "approver"
    ADMIN = "admin"


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    email: str
    tenant_id: UUID
    tenant_name: str
    session_id: UUID
    roles: frozenset[Role]

    def has(self, role: Role) -> bool:
        """Roles are explicit. In particular, admin does not imply investigator or approver."""
        return role in self.roles
