import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { call, type Session } from "./api";
import { Field, Problem, Utc } from "./ui";

export interface Measured {
  metric: string;
  unit: string;
  before: number;
  during: number;
  after: number | null;
}
export type Recovery = "not_attempted" | "observed_improvement" | "no_improvement" | "unknown";
export interface Proposal {
  id: string;
  run_id: string;
  incident_id: string;
  incident: string;
  version: number;
  digest: string;
  proposal: {
    service: string;
    setting: string;
    change_id: string;
    current_value: string;
    new_value: string;
    preconditions: string[];
    expected_effect: string;
    risk: string;
    rollback: string;
    verification: string;
  };
  requested_by: string;
  created_at: string;
  expires_at: string;
  expired: boolean;
  waiting: boolean;
  decision: "approved" | "rejected" | null;
  comment: string | null;
  decided_by: string | null;
  decided_at: string | null;
  outcome: "applied" | "not_applied" | null;
  reason: string | null;
  measured: Measured[] | null;
  recovery: Recovery;
}

export const RECOVERY: Record<Recovery, string> = {
  not_attempted: "Nothing was changed",
  observed_improvement: "✓ The simulated service improved",
  no_improvement: "✕ The simulated service did not improve",
  unknown: "? The result could not be measured",
};

export function MeasuredTable({ items }: { items: Measured[] }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col">Before the incident</th>
            <th scope="col">During it</th>
            <th scope="col">After the change</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.metric}>
              <td>
                {item.metric} ({item.unit})
              </td>
              <td>{item.before}</td>
              <td>{item.during}</td>
              <td>{item.after ?? "Not measured"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function state(item: Proposal): string {
  if (item.waiting && !item.decision && !item.expired) return "⏸ Waiting for a decision";
  if (item.outcome === "applied") return "✓ Approved and applied";
  if (item.decision === "approved") return item.outcome ? "✕ Approved, not applied" : "… Approved, applying";
  if (item.decision === "rejected") return "✕ Rejected";
  return item.expired ? "⊘ Expired" : "⊘ Cancelled";
}

function Decide({ item, session }: { item: Proposal; session: Session }) {
  const client = useQueryClient();
  const [comment, setComment] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const send = useMutation({
    mutationFn: (decision: "approved" | "rejected") =>
      call<Proposal>(`/proposals/${item.id}/decision`, {
        method: "POST",
        body: { decision, version: item.version, digest: item.digest, comment },
        csrf: session.csrf_token,
        key: `${key}-${decision}`,
      }),
    onSettled: () => client.invalidateQueries({ predicate: (query) => query.queryKey[0] !== "session" }),
  });
  if (!session.roles.includes("approver"))
    return <p className="note">Someone with the approver role has to decide.</p>;
  if (item.requested_by === session.email)
    return <p className="note">You started this investigation, so someone else has to decide.</p>;
  return (
    <>
      <Field label="Comment (optional)">
        <textarea maxLength={1000} rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />
      </Field>
      {send.isError && <Problem error={send.error} />}
      <span className="actions">
        <button className="primary" disabled={send.isPending} onClick={() => send.mutate("approved")}>
          Approve the simulated change
        </button>
        <button disabled={send.isPending} onClick={() => send.mutate("rejected")}>
          Reject
        </button>
      </span>
    </>
  );
}

export function ProposalPanel({ item, session }: { item: Proposal; session: Session }) {
  const { proposal } = item;
  return (
    <section className="proposal">
      <h3>Proposed change, in the simulation only</h3>
      <p className="lead">
        {proposal.setting}: {proposal.current_value} → {proposal.new_value}
      </p>
      <p>
        <strong>{state(item)}.</strong> Fixed rules made this proposal, not the AI. It undoes{" "}
        {proposal.change_id} on {proposal.service}.
      </p>
      <dl>
        <dt>Expected</dt>
        <dd>{proposal.expected_effect}</dd>
        <dt>Risk</dt>
        <dd>{proposal.risk}</dd>
        <dt>Undo</dt>
        <dd>{proposal.rollback}</dd>
        <dt>Check</dt>
        <dd>{proposal.verification}</dd>
        <dt>Requires</dt>
        <dd>{proposal.preconditions.join(" ")}</dd>
        <dt>Asked by</dt>
        <dd>{item.requested_by}</dd>
        {!item.decision && (
          <>
            <dt>Expires</dt>
            <dd>
              <Utc value={item.expires_at} />
            </dd>
          </>
        )}
        {item.decision && (
          <>
            <dt>Decided by</dt>
            <dd>
              {item.decided_by}
              {item.comment && `: ${item.comment}`}
            </dd>
          </>
        )}
        {item.outcome && (
          <>
            <dt>Result</dt>
            <dd>
              {item.reason} {item.outcome === "applied" && RECOVERY[item.recovery]}
            </dd>
          </>
        )}
      </dl>
      {item.measured && item.measured.length > 0 && <MeasuredTable items={item.measured} />}
      {item.waiting && !item.decision && !item.expired && <Decide item={item} session={session} />}
    </section>
  );
}

export function Approvals({ session }: { session: Session }) {
  const list = useQuery({
    queryKey: ["proposals"],
    queryFn: () => call<Proposal[]>("/proposals"),
    refetchInterval: 5000,
  });
  if (list.isPending) return <p>Loading…</p>;
  if (list.isError) return <Problem error={list.error} />;
  return (
    <>
      <div className="title">
        <h1>Approvals</h1>
        <span className="banner">Simulation</span>
      </div>
      {list.data.length === 0 && (
        <section className="panel empty">
          <h2>Nothing to approve</h2>
          <p>A proposal appears here when an investigation finds a cause with a known safe fix.</p>
        </section>
      )}
      {list.data.map((item) => (
        <section className="panel" key={item.id}>
          <h2>
            <Link to={`/incidents/${item.incident_id}`}>{item.incident}</Link>
          </h2>
          <ProposalPanel item={item} session={session} />
        </section>
      ))}
    </>
  );
}
