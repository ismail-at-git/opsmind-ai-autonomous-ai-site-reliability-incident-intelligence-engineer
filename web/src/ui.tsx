import type { ReactNode } from "react";
import { ApiError, type RunStatus } from "./api";

const RUN_LABEL: Record<RunStatus, string> = {
  queued: "… Queued",
  running: "▶ Running",
  waiting_approval: "⏸ Waiting for approval",
  completed: "✓ Completed",
  partial: "◐ Partial",
  failed: "✕ Failed",
  cancelled: "⊘ Cancelled",
};

export function RunBadge({ status }: { status: RunStatus | null }) {
  if (!status) return <span className="muted">No runs</span>;
  return <span className={`status ${status}`}>{RUN_LABEL[status]}</span>;
}

export function Utc({ value }: { value: string }) {
  const date = new Date(value);
  return (
    <time dateTime={value} title={`Your time: ${date.toLocaleString()}`}>
      {date.toISOString().slice(0, 19).replace("T", " ")} UTC
    </time>
  );
}

export function Problem({ error }: { error: Error }) {
  const fields = error instanceof ApiError ? error.fields : [];
  return (
    <div className="problem" role="alert">
      <strong>{error.message}</strong>
      {fields.length > 0 && (
        <ul>
          {fields.map((field) => (
            <li key={field}>{field}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}
