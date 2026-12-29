import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { call, isActive, type Run } from "./api";
import { Problem, Utc } from "./ui";

interface Statistics {
  samples: number;
  minimum: number;
  maximum: number;
  median: number;
  mean: number | null;
}
interface Change {
  id: string;
  service: string;
  change_type: string;
  revision: string;
  started_at: string;
  finished_at: string;
  summary: string;
}
interface Passage {
  id: string;
  document: string;
  version: number;
  heading: string;
  start_line: number;
  end_line: number;
  text: string;
}
type Data =
  | {
      kind: "log_summary";
      total: number;
      late_records: number;
      groups: {
        level: string;
        error_code: string | null;
        revision: string;
        count: number;
        first_at: string;
        last_at: string;
      }[];
    }
  | {
      kind: "log_records";
      total_matches: number;
      records: { id: string; at: string; level: string; revision: string; message: string }[];
    }
  | { kind: "metric_series"; metric: string; unit: string; points: { at: string; value: number }[] }
  | {
      kind: "comparison";
      metric: string;
      unit: string;
      baseline: Statistics | null;
      incident: Statistics | null;
      median_ratio: number | null;
    }
  | { kind: "changes"; changes: Change[] }
  | {
      kind: "change_diff";
      change: Change;
      entries: { key: string; before: string | null; after: string | null }[];
    }
  | {
      kind: "passages";
      path: "hybrid" | "dense" | "lexical_only";
      reranking_model: string | null;
      passages: Passage[];
    }
  | { kind: "passage"; passage: Passage };

export interface EvidenceItem {
  id: string;
  number: number;
  evidence_class: string;
  tool: string;
  request: Record<string, unknown>;
  result: {
    status: "ok" | "empty" | "unavailable" | "error";
    data: Data | null;
    gaps: { start: string; end: string; reason: string }[];
    truncated: boolean;
    notes: string[];
    error_code: string | null;
  };
  dataset: string;
  fingerprint: string;
  collected_at: string;
}

const STATUS = {
  ok: "✓ Data",
  empty: "○ Nothing found",
  unavailable: "? Not recorded",
  error: "✕ Failed",
};

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {head.map((name) => (
              <th scope="col" key={name}>
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              {row.map((cell, column) => (
                <td key={column}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const SEARCHES = {
  hybrid: "Searched by meaning and by words",
  dense: "Searched by meaning",
  lexical_only: "Searched by words only, because the search models are missing",
};

function Quote({ passage }: { passage: Passage }) {
  return (
    <figure className="passage">
      <figcaption>
        <strong>{passage.heading}</strong>{" "}
        <span className="muted small">
          {passage.document} v{passage.version},{" "}
          {passage.start_line === passage.end_line
            ? `line ${passage.start_line}`
            : `lines ${passage.start_line}–${passage.end_line}`}
        </span>
      </figcaption>
      <blockquote>{passage.text}</blockquote>
    </figure>
  );
}

const time = (value: string) => value.slice(11, 19);

function Content({ data }: { data: Data }) {
  switch (data.kind) {
    case "log_summary":
      return (
        <Table
          head={["Level", "Error code", "Revision", "Records", "First (UTC)", "Last (UTC)"]}
          rows={data.groups.map((group) => [
            group.level,
            group.error_code ?? "none",
            group.revision,
            group.count,
            time(group.first_at),
            time(group.last_at),
          ])}
        />
      );
    case "log_records":
      return (
        <>
          <p className="muted">
            Showing {data.records.length} of {data.total_matches} matching records.
          </p>
          <Table
            head={["ID", "Time (UTC)", "Revision", "Message"]}
            rows={data.records.map((r) => [r.id, time(r.at), r.revision, r.message])}
          />
        </>
      );
    case "metric_series":
      return (
        <Table
          head={["Time (UTC)", `${data.metric} (${data.unit})`]}
          rows={data.points.map((point) => [time(point.at), point.value])}
        />
      );
    case "comparison":
      return (
        <Table
          head={[`${data.metric} (${data.unit})`, "Median", "Minimum", "Maximum", "Minutes"]}
          rows={[
            ["Before", data.baseline] as const,
            ["During the incident", data.incident] as const,
          ].map(([name, s]) =>
            s ? [name, s.median, s.minimum, s.maximum, s.samples] : [name, "no data", "", "", 0],
          )}
        />
      );
    case "changes":
      return (
        <Table
          head={["Change", "Service", "Type", "Revision", "Started (UTC)", "Summary"]}
          rows={data.changes.map((change) => [
            change.id,
            change.service,
            change.change_type,
            change.revision,
            time(change.started_at),
            change.summary,
          ])}
        />
      );
    case "change_diff":
      return (
        <Table
          head={[`${data.change.id}: setting`, "Before", "After"]}
          rows={data.entries.map((entry) => [
            entry.key,
            entry.before ?? "not set",
            entry.after ?? "removed",
          ])}
        />
      );
    case "passages":
      return (
        <>
          <p className="muted">
            {SEARCHES[data.path]}
            {data.reranking_model ? ", then reranked." : "."}
          </p>
          {data.passages.map((passage) => (
            <Quote key={passage.id} passage={passage} />
          ))}
        </>
      );
    case "passage":
      return <Quote passage={data.passage} />;
  }
}

function Item({ item }: { item: EvidenceItem }) {
  const anchor = `evidence-${item.id}`;
  const element = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    // Opens the item when a link to it is followed, also when that happens on this page.
    const follow = () => {
      if (window.location.hash !== `#${anchor}`) return;
      setOpen(true);
      element.current?.scrollIntoView();
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, [anchor]);
  const { result } = item;
  const { service: asked, query } = item.request;
  const service = typeof asked === "string" ? asked : "all services";
  const text = typeof query === "string" ? `, “${query}”` : "";
  const metric = typeof item.request.metric === "string" ? `, ${item.request.metric}` : "";
  return (
    <details className="evidence" id={anchor} ref={element} open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <strong>E{item.number}</strong> <span className={`result ${result.status}`}>{STATUS[result.status]}</span>{" "}
        {item.tool.replaceAll("_", " ")}: {service}
        {metric}
        {text}
      </summary>
      {result.error_code && <p>Reason: {result.error_code}</p>}
      {result.gaps.map((gap) => (
        <p key={gap.start} className="problem">
          Not recorded from {time(gap.start)} to {time(gap.end)} UTC: {gap.reason}
        </p>
      ))}
      {result.data && <Content data={result.data} />}
      {result.notes.map((note) => (
        <p className="muted" key={note}>
          {note}
        </p>
      ))}
      <p className="muted small">
        {item.evidence_class} · {item.evidence_class === "guidance" ? "runbooks at the time of" : "synthetic dataset"}{" "}
        {item.dataset} · collected{" "}
        <Utc value={item.collected_at} /> · fingerprint {item.fingerprint.slice(0, 12)} ·{" "}
        <a href={`#${anchor}`}>link</a>
      </p>
    </details>
  );
}

export function useEvidence(run: Run) {
  return useQuery({
    // last_seq grows with each step, so new evidence is loaded as it arrives.
    queryKey: ["evidence", run.id, run.last_seq],
    queryFn: () => call<EvidenceItem[]>(`/runs/${run.id}/evidence`),
    placeholderData: (previous) => previous,
  });
}

export function EvidenceList({ run }: { run: Run }) {
  const evidence = useEvidence(run);
  if (evidence.isError) return <Problem error={evidence.error} />;
  if (evidence.isPending) return <p>Loading evidence…</p>;
  return (
    <>
      <h3>Evidence</h3>
      {evidence.data.length === 0 && (
        <p className="muted">{isActive(run.status) ? "Collecting…" : "No evidence was collected."}</p>
      )}
      {evidence.data.map((item) => (
        <Item key={item.id} item={item} />
      ))}
    </>
  );
}
