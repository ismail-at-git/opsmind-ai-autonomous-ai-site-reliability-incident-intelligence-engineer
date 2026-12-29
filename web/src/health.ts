export interface Readiness {
  status: "ready" | "not_ready";
  database: "ok" | "unavailable";
  database_schema: "current" | "not_current" | "unknown";
}

function isReadiness(value: unknown): value is Readiness {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    "database" in value &&
    "database_schema" in value
  );
}

/** A 503 is a real answer about the system, so it is returned rather than thrown. */
export async function fetchReadiness(signal?: AbortSignal): Promise<Readiness> {
  const response = await fetch("/api/v1/health/ready", { signal: signal ?? null });
  if (response.ok || response.status === 503) {
    const body: unknown = await response.json();
    if (isReadiness(body)) return body;
  }
  throw new Error("The API gave an unexpected answer.");
}
