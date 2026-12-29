"""The only change the app can make: restoring one simulated setting. Code decides, not the AI."""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from opsmind.domain import evidence as e
from opsmind.domain.investigation import (
    ActionResult,
    Decided,
    Diagnosis,
    Hypothesis,
    Measured,
    Recovery,
)

# Settings that may be restored, with the highest value that may be set.
RESTORABLE = {"db.pool.max_connections": 60}


class ProposalBody(BaseModel):
    """What is approved. The digest covers every field, so any change needs a new approval."""

    schema_version: Literal["1"] = "1"
    action: Literal["restore_simulated_setting"] = "restore_simulated_setting"
    environment: Literal["simulation"] = "simulation"
    service: str
    setting: str
    change_id: str
    current_value: str
    new_value: str
    required_role: Literal["approver"] = "approver"
    preconditions: list[str]
    expected_effect: str
    risk: str
    rollback: str
    verification: str

    @property
    def digest(self) -> str:
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()


def propose(
    diagnosis: Diagnosis,
    hypotheses: Sequence[Hypothesis],
    results: Sequence[e.ToolResult],
    service: str,
) -> ProposalBody | None:
    """A proposal only if the cause is well supported and is a setting on the allowlist."""
    if diagnosis is not Diagnosis.PROBABLE_CAUSE or not hypotheses:
        return None
    for result in results:
        data = result.data
        if (
            not isinstance(data, e.ChangeDiff)
            or data.change.id != hypotheses[0].change_id
            or data.change.service != service
            or data.change.change_type != "config"
        ):
            continue
        for entry in data.entries:
            highest = RESTORABLE.get(entry.key)
            if highest is None or entry.before is None or entry.after is None:
                continue
            if not entry.before.isdigit() or not 0 < int(entry.before) <= highest:
                continue
            return ProposalBody(
                service=service,
                setting=entry.key,
                change_id=data.change.id,
                current_value=entry.after,
                new_value=entry.before,
                preconditions=[
                    f"{entry.key} is still {entry.after}.",
                    "A person who did not start this investigation approves it.",
                ],
                expected_effect="Requests should wait less for a connection.",
                risk=f"More connections use more of the database. The limit is {highest}.",
                rollback=f"Set {entry.key} back to {entry.after}.",
                verification="Compare errors and waiting time for the next 10 simulated minutes.",
            )
    return None


class ActionRecord(BaseModel):
    """The proposal and everything that happened to it, for the report and the screens."""

    id: UUID
    run_id: UUID
    incident_id: UUID
    incident: str
    version: int
    digest: str
    proposal: ProposalBody
    requested_by: str
    created_at: datetime
    expires_at: datetime
    expired: bool
    waiting: bool
    decision: Decided | None
    comment: str | None
    decided_by: str | None
    decided_at: datetime | None
    outcome: Literal["applied", "not_applied"] | None
    reason: str | None
    measured: list[Measured] | None
    recovery: Recovery

    @classmethod
    def from_row(cls, row: Any) -> "ActionRecord":
        return cls.model_validate(dict(row))

    def for_report(self) -> ActionResult:
        """Without the people: a report may be exported, and the audit log knows who decided."""
        return ActionResult(
            proposal_id=self.id,
            digest=self.digest,
            service=self.proposal.service,
            setting=self.proposal.setting,
            current_value=self.proposal.current_value,
            new_value=self.proposal.new_value,
            decision=self.decision,
            decided_at=self.decided_at,
            outcome=self.outcome,
            reason=self.reason,
            measured=self.measured,
        )


def judge(measured: Sequence[Measured]) -> Recovery:
    """Improvement means that errors and waiting both returned most of the way to normal."""
    if not measured or any(item.after is None for item in measured):
        return "unknown"
    returned = [
        (item.during - item.after) >= 0.8 * (item.during - item.before)
        for item in measured
        if item.after is not None and item.during > item.before
    ]
    return "observed_improvement" if returned and all(returned) else "no_improvement"
