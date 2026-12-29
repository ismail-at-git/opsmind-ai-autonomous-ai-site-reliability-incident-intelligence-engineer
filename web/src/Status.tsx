import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { call, sessionQuery, type Capabilities } from "./api";
import { fetchReadiness } from "./health";
import { Problem, Utc } from "./ui";

const DATABASE = { ok: "Connected", unavailable: "Unavailable" };
const SCHEMA = {
  current: "Up to date",
  not_current: "Needs migration",
  unknown: "Unknown while the database is unavailable",
};

function Check({ name, ok, detail }: { name: string; ok: boolean; detail: string }) {
  return (
    <li>
      <span className={ok ? "badge good" : "badge bad"}>{ok ? "✓ OK" : "✕ Problem"}</span>
      <strong>{name}</strong>
      <span>{detail}</span>
    </li>
  );
}

const PROVIDERS = { gemini: "Google Gemini", claude: "Anthropic Claude" };

function Features() {
  const { data, isPending, isError, error } = useQuery({
    queryKey: ["capabilities"],
    queryFn: () => call<Capabilities>("/capabilities"),
  });
  if (isPending) return <p>Checking…</p>;
  if (isError) return <Problem error={error} />;
  const { ai, library } = data;
  return (
    <ul className="checks">
      <Setting
        name="AI model"
        set={ai.provider !== null && ai.key_present}
        detail={
          ai.provider === null
            ? "No AI has been chosen."
            : `${PROVIDERS[ai.provider]}, ${ai.model}. ${
                ai.key_present ? "A key is set; check-ai tests it." : "Its key is missing."
              }`
        }
      />
      <Setting
        name="Runbook library"
        set={library !== null}
        detail={
          library ? (
            <>
              {library.runbooks} runbooks, indexed <Utc value={library.indexed_at} />
            </>
          ) : (
            "Nothing has been indexed."
          )
        }
      />
    </ul>
  );
}

/** Configured is not the same as working, so this never says "OK". */
function Setting({ name, set, detail }: { name: string; set: boolean; detail: ReactNode }) {
  return (
    <li>
      <span className={set ? "badge good" : "badge off"}>{set ? "Set up" : "Not set up"}</span>
      <strong>{name}</strong>
      <span>{detail}</span>
    </li>
  );
}

export function SystemStatus() {
  const session = useQuery(sessionQuery);
  const { data, isPending, isError } = useQuery({
    queryKey: ["readiness"],
    queryFn: ({ signal }) => fetchReadiness(signal),
    refetchInterval: 5000,
    retry: false,
  });
  return (
    <>
      <h1>System status</h1>
      <section className="panel" aria-live="polite">
        {isPending ? (
          <p>Checking…</p>
        ) : (
          <ul className="checks">
            {/* After a failed request, older data must not be shown as current. */}
            <Check name="API" ok={!isError} detail={isError ? "Not reachable" : "Responding"} />
            {!isError && (
              <>
                <Check
                  name="Database"
                  ok={data.database === "ok"}
                  detail={DATABASE[data.database]}
                />
                <Check
                  name="Database schema"
                  ok={data.database_schema === "current"}
                  detail={SCHEMA[data.database_schema]}
                />
              </>
            )}
          </ul>
        )}
        <p className="note">Checked every 5 seconds.</p>
      </section>
      {session.data && (
        <section className="panel">
          <h2>Features</h2>
          <Features />
          <p className="note">
            Collecting evidence works without an AI. An investigation needs an AI model.
          </p>
        </section>
      )}
    </>
  );
}
