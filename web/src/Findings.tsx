import { useQuery } from "@tanstack/react-query";
import { ApiError, call, isActive, type Run, type Session } from "./api";
import { ProposalPanel, type Proposal, type Recovery } from "./Approvals";
import { useEvidence } from "./Evidence";
import { ReviewForm } from "./Memory";
import { Problem, Utc } from "./ui";

type Confidence = "insufficient" | "tentative" | "supported_probable";
interface Claim {
  label: string;
  statement: string;
  evidence: string;
  quote: string;
  relation: "supports" | "contradicts";
  problems: string[];
  review: "supported" | "partly" | "not_supported" | null;
  review_reason: string | null;
}
interface Hypothesis {
  label: string;
  title: string;
  mechanism: string;
  claims: Claim[];
  missing: string[];
  confidence: Confidence;
  reasons: string[];
}
export interface Report {
  stage: "preliminary" | "final";
  reported: string;
  recovery: Recovery;
  timeline: { at: string; event: string; evidence: string | null }[];
  diagnosis: "probable_cause" | "inconclusive";
  confidence: Confidence;
  summary: string;
  impact: Claim[];
  hypotheses: Hypothesis[];
  gaps: { label: string; note: string }[];
  recommendations: {
    action: string;
    reason: string;
    evidence: string[];
    preconditions: string[];
    risk: string;
    rollback: string;
    verification: string;
  }[];
  warnings: string[];
  usage: { calls: number; unknown_calls: number; input_tokens: number; output_tokens: number; models: string[] };
  limitations: string[];
}

const CONFIDENCE: Record<Confidence, string> = {
  insufficient: "Not enough evidence",
  tentative: "Tentative",
  supported_probable: "Well supported",
};
const REVIEW = { supported: "agrees", partly: "partly agrees", not_supported: "disagrees" };

type Links = Map<string, string>;

function Citation({ label, links }: { label: string; links: Links }) {
  const id = links.get(label);
  return id ? <a href={`#evidence-${id}`}>{label}</a> : <span>{label} (does not exist)</span>;
}

function Claims({ claims, links }: { claims: Claim[]; links: Links }) {
  return (
    <ul className="claims">
      {claims.map((claim) => (
        <li key={claim.label}>
          <span className={claim.problems.length ? "bad" : claim.relation === "supports" ? "good" : "off"}>
            {claim.problems.length ? "✕ Not used" : claim.relation === "supports" ? "+ For" : "− Against"}
          </span>
          <div>
            {claim.statement} <Citation label={claim.evidence} links={links} />
            <div className="muted small">
              “{claim.quote}”{claim.review && ` · AI reviewer ${REVIEW[claim.review]}`}
              {claim.review && claim.review !== "supported" && `: ${claim.review_reason ?? ""}`}
            </div>
            {claim.problems.map((problem) => (
              <div className="bad small" key={problem}>
                {problem}
              </div>
            ))}
          </div>
        </li>
      ))}
    </ul>
  );
}

function List({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </>
  );
}

export function Findings({ run, session }: { run: Run; session: Session }) {
  const report = useQuery({
    queryKey: ["report", run.id, run.status],
    queryFn: () => call<{ version: number; report: Report }>(`/runs/${run.id}/report`),
    retry: false,
  });
  const proposal = useQuery({
    queryKey: ["proposal", run.id, run.status],
    queryFn: () => call<Proposal | null>(`/runs/${run.id}/proposal`),
  });
  const evidence = useEvidence(run);
  if (report.isPending) return <p>Loading the findings…</p>;
  if (report.isError) {
    if (report.error instanceof ApiError && report.error.status === 404)
      return <p className="muted">This run ended without a report. The activity shows why.</p>;
    return <Problem error={report.error} />;
  }
  const { report: found, version } = report.data;
  const links: Links = new Map(evidence.data?.map((item) => [`E${item.number}`, item.id]));
  const probable = found.diagnosis === "probable_cause";
  return (
    <section className="findings">
      <h3>{probable ? "Probable cause" : "No cause established"}</h3>
      {probable && <p className="lead">{found.hypotheses[0]?.title}</p>}
      <p>
        <strong>{CONFIDENCE[found.confidence]}.</strong> {found.summary}
      </p>
      {proposal.data && <ProposalPanel item={proposal.data} session={session} />}
      {proposal.isError && <Problem error={proposal.error} />}
      {found.impact.length > 0 && (
        <>
          <h4>Measured impact</h4>
          <Claims claims={found.impact} links={links} />
        </>
      )}
      {found.hypotheses.length > 0 && <h4>Possible causes compared</h4>}
      {found.hypotheses.map((hypothesis, index) => (
        <details className="evidence" key={hypothesis.label} open={index === 0}>
          <summary>
            <strong>{hypothesis.title}</strong>{" "}
            <span className="muted">{CONFIDENCE[hypothesis.confidence]}</span>
          </summary>
          <p>{hypothesis.mechanism}</p>
          <Claims claims={hypothesis.claims} links={links} />
          <List title="Why the confidence is not higher" items={hypothesis.reasons} />
          <List title="What would settle it" items={hypothesis.missing} />
        </details>
      ))}
      {found.recommendations.length > 0 && <h4>Recommended next steps</h4>}
      {found.recommendations.map((item) => (
        <details className="evidence" key={item.action}>
          <summary>{item.action}</summary>
          <p>
            {item.reason}{" "}
            {item.evidence.map((label) => (
              <span key={label}>
                <Citation label={label} links={links} />{" "}
              </span>
            ))}
          </p>
          <List title="Before you start" items={item.preconditions} />
          <dl>
            <dt>Risk</dt>
            <dd>{item.risk}</dd>
            <dt>Undo</dt>
            <dd>{item.rollback}</dd>
            <dt>Check</dt>
            <dd>{item.verification}</dd>
          </dl>
        </details>
      ))}
      {found.timeline.length > 0 && (
        <details className="evidence">
          <summary>Timeline</summary>
          <ol className="events">
            {found.timeline.map((entry) => (
              <li key={`${entry.at}${entry.event}`}>
                <Utc value={entry.at} />
                <span>{entry.evidence && <Citation label={entry.evidence} links={links} />}</span>
                <span>{entry.event}</span>
              </li>
            ))}
          </ol>
        </details>
      )}
      <List title="Missing data" items={found.gaps.map((gap) => `${gap.label}: ${gap.note}`)} />
      <List title="Warnings" items={found.warnings} />
      <p className="muted small">
        {found.limitations.join(" ")} {found.usage.calls} AI calls
        {found.usage.models.length > 0 && ` to ${found.usage.models.join(", ")}`},{" "}
        {found.usage.input_tokens + found.usage.output_tokens} tokens
        {found.usage.unknown_calls > 0 && `, plus ${found.usage.unknown_calls} calls of unknown size`}.
      </p>
      <p>
        Report version {version}, {found.stage}.{" "}
        <a href={`/api/v1/runs/${run.id}/report.md`} download>
          Download as Markdown
        </a>{" "}
        ·{" "}
        <a href={`/api/v1/runs/${run.id}/export`} download>
          Download everything as JSON
        </a>
      </p>
      {!isActive(run.status) && <ReviewForm run={run} report={found} session={session} />}
    </section>
  );
}
