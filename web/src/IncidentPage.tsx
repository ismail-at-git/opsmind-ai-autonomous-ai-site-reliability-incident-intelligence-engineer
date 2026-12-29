import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router";
import { call, isActive, type Capabilities, type Incident, type Run, type RunEvent, type RunKind, type Session } from "./api";
import { EvidenceList } from "./Evidence";
import { Findings } from "./Findings";
import { Field, Problem, RunBadge, Utc } from "./ui";

const RUN_NAME: Record<RunKind, string> = {
  queue_diagnostic: "Queue check",
  evidence_collection: "Evidence collection",
  investigation: "Investigation",
};

interface RunOptions {
  profile: Run["profile"];
  memory: boolean;
  search_mode: Run["search_mode"];
  rerank: boolean;
}
const RECOMMENDED: RunOptions = { profile: "roles", memory: true, search_mode: "hybrid", rerank: true };

/** What was switched away from the recommended settings, so a comparison is easy to recognise. */
export function differences(run: RunOptions): string {
  return [
    run.profile === "single" && "one AI call",
    !run.memory && "no reviewed incidents",
    run.search_mode === "dense" && "search by meaning only",
    !run.rerank && "no reranking",
  ]
    .filter(Boolean)
    .join(", ");
}

function Experiment({ value, onChange }: { value: RunOptions; onChange: (value: RunOptions) => void }) {
  return (
    <details className="experiment">
      <summary>Compare settings{differences(value) && `: ${differences(value)}`}</summary>
      <p className="muted">For experiments. Change one thing and investigate the same incident again.</p>
      <div className="row">
        <Field label="AI">
          <select
            value={value.profile}
            onChange={(e) => onChange({ ...value, profile: e.target.value as RunOptions["profile"] })}
          >
            <option value="roles">Separate roles (recommended)</option>
            <option value="single">One call for everything</option>
          </select>
        </Field>
        <Field label="Runbook search">
          <select
            value={value.search_mode}
            onChange={(e) => onChange({ ...value, search_mode: e.target.value as RunOptions["search_mode"] })}
          >
            <option value="hybrid">By meaning and by words (recommended)</option>
            <option value="dense">By meaning only</option>
          </select>
        </Field>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={value.rerank}
          onChange={(e) => onChange({ ...value, rerank: e.target.checked })}
        />{" "}
        Rerank the search results
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={value.memory}
          onChange={(e) => onChange({ ...value, memory: e.target.checked })}
        />{" "}
        Look at reviewed incidents
      </label>
    </details>
  );
}

/** Adds only events after the last one shown, so reconnecting cannot repeat or skip any. */
export function mergeEvents(known: RunEvent[], fresh: RunEvent[]): RunEvent[] {
  const last = known.at(-1)?.seq ?? 0;
  return [...known, ...fresh.filter((event) => event.seq > last)];
}

function Activity({ run }: { run: Run }) {
  const client = useQueryClient();
  const queryKey = ["events", run.id];
  const events = useQuery({
    queryKey,
    queryFn: async () => {
      const known = client.getQueryData<RunEvent[]>(queryKey) ?? [];
      const after = known.at(-1)?.seq ?? 0;
      return mergeEvents(known, await call<RunEvent[]>(`/runs/${run.id}/events?after_seq=${after}`));
    },
    // Keep asking until every event of a finished run has arrived.
    refetchInterval: (query) =>
      isActive(run.status) || (query.state.data?.at(-1)?.seq ?? 0) < run.last_seq ? 1000 : false,
  });
  if (events.isPending) return <p>Loading activity…</p>;
  return (
    <>
      {events.isError && <Problem error={events.error} />}
      <ol className="events">
        {events.data?.map((event) => (
          <li key={event.seq}>
            <Utc value={event.at} />
            <span className="muted">{event.component}</span>
            <span>{event.summary}</span>
          </li>
        ))}
      </ol>
    </>
  );
}

export function IncidentPage({ session }: { session: Session }) {
  const { id = "" } = useParams();
  const client = useQueryClient();
  const [options, setOptions] = useState(RECOMMENDED);
  const [runKey, setRunKey] = useState(() => crypto.randomUUID());
  const incident = useQuery({
    queryKey: ["incident", id],
    queryFn: () => call<Incident>(`/incidents/${id}`),
    retry: false,
  });
  const runs = useQuery({
    queryKey: ["runs", id],
    queryFn: () => call<Run[]>(`/incidents/${id}/runs`),
    enabled: incident.isSuccess,
    refetchInterval: (query) => (query.state.data?.some((run) => isActive(run.status)) ? 1000 : false),
  });
  const features = useQuery({
    queryKey: ["capabilities"],
    queryFn: () => call<Capabilities>("/capabilities"),
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["runs", id] });
  const start = useMutation({
    mutationFn: (kind: RunKind) =>
      call<Run>(`/incidents/${id}/runs`, {
        method: "POST",
        body: { kind, ...options },
        csrf: session.csrf_token,
        key: runKey,
      }),
    onSuccess: () => {
      setRunKey(crypto.randomUUID());
      return refresh();
    },
  });
  const cancel = useMutation({
    mutationFn: (runId: string) =>
      call<Run>(`/runs/${runId}/cancel`, { method: "POST", csrf: session.csrf_token }),
    onSettled: refresh,
  });

  if (incident.isPending) return <p>Loading…</p>;
  if (incident.isError) return <Problem error={incident.error} />;
  const canRun = session.roles.includes("investigator");
  const active = runs.data?.find((run) => isActive(run.status));
  const problem = start.error ?? cancel.error ?? runs.error;
  return (
    <>
      <div className="title">
        <h1>{incident.data.title}</h1>
        <span className="banner">Simulation</span>
      </div>
      <section className="panel">
        <p className="description">{incident.data.description}</p>
        <dl>
          <dt>Service</dt>
          <dd>{incident.data.service}</dd>
          <dt>Reported severity</dt>
          <dd>{incident.data.reported_severity.toUpperCase()}</dd>
          <dt>Window</dt>
          <dd>
            <Utc value={incident.data.window_start} /> to <Utc value={incident.data.window_end} />
          </dd>
        </dl>
      </section>
      <div className="title">
        <h2>Runs</h2>
        {canRun && !active && (
          <span className="actions">
            {incident.data.snapshot_id && (
              <button
                className="primary"
                disabled={start.isPending || !runs.isSuccess || !features.data?.ai.key_present}
                onClick={() => start.mutate("investigation")}
              >
                Investigate with AI
              </button>
            )}
            {incident.data.snapshot_id && (
              <button
                disabled={start.isPending || !runs.isSuccess}
                onClick={() => start.mutate("evidence_collection")}
              >
                Collect evidence
              </button>
            )}
            <button
              disabled={start.isPending || !runs.isSuccess}
              onClick={() => start.mutate("queue_diagnostic")}
            >
              Run queue check
            </button>
          </span>
        )}
        {canRun && active && (
          <button
            disabled={cancel.isPending || active.cancel_requested}
            onClick={() => cancel.mutate(active.id)}
          >
            {active.cancel_requested ? "Cancelling…" : "Cancel run"}
          </button>
        )}
      </div>
      <p className="muted">
        An investigation takes a few minutes. An AI compares possible causes, and code checks its
        quotes and numbers. Collecting evidence uses no AI and draws no conclusion.
        {features.data?.ai.key_present === false && " No AI model has been set up yet."}
      </p>
      {canRun && !active && incident.data.snapshot_id && (
        <Experiment
          value={options}
          onChange={(value) => {
            setOptions(value);
            setRunKey(crypto.randomUUID());
          }}
        />
      )}
      {problem && <Problem error={problem} />}
      {runs.isSuccess && runs.data.length === 0 && (
        <section className="panel empty">
          <p>No runs yet.</p>
        </section>
      )}
      {runs.data?.map((run, index) => (
        <details className="panel" key={run.id} open={index === 0}>
          <summary>
            <RunBadge status={run.status} /> {RUN_NAME[run.kind]}, <Utc value={run.created_at} />
            {run.kind === "investigation" && differences(run) && (
              <span className="muted"> ({differences(run)})</span>
            )}
          </summary>
          {run.kind === "investigation" && run.status !== "queued" && run.status !== "running" && (
            <Findings run={run} session={session} />
          )}
          <Activity run={run} />
          {run.kind !== "queue_diagnostic" && <EvidenceList run={run} />}
        </details>
      ))}
    </>
  );
}
