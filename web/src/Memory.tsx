import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { call, type Run, type Session } from "./api";
import type { Report } from "./Findings";
import { Field, Problem, Utc } from "./ui";

interface Words {
  title: string;
  symptoms: string;
  cause: string;
  outcome: string;
  caveats: string;
}
interface Episode extends Words {
  id: string;
  run_id: string;
  incident_id: string;
  service: string;
  as_of: string;
  reviewed_by: string;
  reviewed_at: string;
  revoked_at: string | null;
}

const episodesQuery = { queryKey: ["episodes"], queryFn: () => call<Episode[]>("/episodes") };
const LABELS: [keyof Words, string, number][] = [
  ["title", "Title", 200],
  ["symptoms", "What people noticed", 1000],
  ["cause", "What caused it", 1000],
  ["outcome", "What helped", 1000],
  ["caveats", "What is uncertain (optional)", 1000],
];
const OUTCOME: Record<Report["recovery"], string> = {
  not_attempted: "Nothing was changed.",
  observed_improvement: "The simulated change helped.",
  no_improvement: "The simulated change did not help.",
  unknown: "The result is not known.",
};

/** Starts from the report, but only the words a person submits here are remembered. */
export function ReviewForm({ run, report, session }: { run: Run; report: Report; session: Session }) {
  const client = useQueryClient();
  const known = useQuery(episodesQuery);
  const [key] = useState(() => crypto.randomUUID());
  const [words, setWords] = useState<Words>(() => ({
    title: (report.hypotheses[0]?.title ?? "").slice(0, 200),
    symptoms: report.reported.slice(0, 1000),
    cause: (report.diagnosis === "probable_cause" ? report.hypotheses[0]?.mechanism ?? "" : "").slice(0, 1000),
    outcome: OUTCOME[report.recovery],
    caveats: "Synthetic data.",
  }));
  const save = useMutation({
    mutationFn: () =>
      call<Episode>(`/runs/${run.id}/episode`, {
        method: "POST",
        body: words,
        csrf: session.csrf_token,
        key,
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["episodes"] }),
  });
  if (!session.roles.includes("approver") || !known.isSuccess) return null;
  if (known.data.some((item) => item.run_id === run.id && !item.revoked_at))
    return (
      <p className="note">
        Later investigations can use this one. <Link to="/memory">See reviewed incidents</Link>
      </p>
    );
  return (
    <details>
      <summary>Review this and remember it</summary>
      <p className="muted">Correct the text first. Later investigations will see exactly these words.</p>
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        {LABELS.map(([name, label, limit]) => (
          <Field label={label} key={name}>
            <textarea
              rows={name === "title" ? 1 : 2}
              maxLength={limit}
              required={name !== "caveats"}
              value={words[name]}
              onChange={(event) => setWords({ ...words, [name]: event.target.value })}
            />
          </Field>
        ))}
        {save.isError && <Problem error={save.error} />}
        <button className="primary" disabled={save.isPending}>
          Save the reviewed incident
        </button>
      </form>
    </details>
  );
}

export function Memory({ session }: { session: Session }) {
  const client = useQueryClient();
  const list = useQuery(episodesQuery);
  const revoke = useMutation({
    mutationFn: (id: string) =>
      call<Episode>(`/episodes/${id}/revoke`, { method: "POST", csrf: session.csrf_token }),
    onSettled: () => client.invalidateQueries({ queryKey: ["episodes"] }),
  });
  if (list.isPending) return <p>Loading…</p>;
  if (list.isError) return <Problem error={list.error} />;
  return (
    <>
      <h1>Reviewed incidents</h1>
      <p className="muted">
        Later investigations may read these for ideas. They never count as evidence for a new cause.
      </p>
      {revoke.isError && <Problem error={revoke.error} />}
      {list.data.length === 0 && (
        <section className="panel empty">
          <h2>Nothing has been reviewed</h2>
          <p>An approver can review a finished investigation on its incident page.</p>
        </section>
      )}
      {list.data.map((item) => (
        <section className="panel" key={item.id}>
          <div className="title">
            <h2>
              <Link to={`/incidents/${item.incident_id}`}>{item.title}</Link>
            </h2>
            {item.revoked_at ? (
              <span className="muted">⊘ Withdrawn</span>
            ) : (
              session.roles.includes("approver") && (
                <button disabled={revoke.isPending} onClick={() => revoke.mutate(item.id)}>
                  Withdraw
                </button>
              )
            )}
          </div>
          <dl>
            <dt>Service</dt>
            <dd>
              {item.service}, <Utc value={item.as_of} />
            </dd>
            {LABELS.slice(1).map(([name, label]) => (
              <div className="pair" key={name}>
                <dt>{label.replace(" (optional)", "")}</dt>
                <dd>{item[name] || "Nothing noted"}</dd>
              </div>
            ))}
            <dt>Reviewed by</dt>
            <dd>{item.reviewed_by}</dd>
          </dl>
        </section>
      ))}
    </>
  );
}
