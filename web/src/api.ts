import { queryOptions } from "@tanstack/react-query";

export interface Session {
  user_id: string;
  email: string;
  tenant: string;
  roles: string[];
  csrf_token: string;
}
export interface Service {
  id: string;
  name: string;
}
export interface Dataset {
  id: string;
  code: string;
  version: number;
  service_id: string;
  service: string;
  reported_symptoms: string;
  window_start: string;
  window_end: string;
}
export interface Capabilities {
  ai: { provider: "gemini" | "claude" | null; model: string | null; key_present: boolean };
  library: { runbooks: number; embedding_model: string; indexed_at: string } | null;
}
export type RunStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "completed"
  | "partial"
  | "failed"
  | "cancelled";
export interface Incident {
  id: string;
  service_id: string;
  service: string;
  title: string;
  description: string;
  environment: string;
  reported_severity: string;
  window_start: string;
  window_end: string;
  created_at: string;
  snapshot_id: string | null;
  latest_run_status: RunStatus | null;
}
export type RunKind = "queue_diagnostic" | "evidence_collection" | "investigation";
export interface Run {
  id: string;
  incident_id: string;
  kind: RunKind;
  profile: "roles" | "single";
  memory: boolean;
  search_mode: "hybrid" | "dense";
  rerank: boolean;
  status: RunStatus;
  diagnosis: "probable_cause" | "inconclusive" | null;
  stop_reason: string | null;
  last_seq: number;
  attempts: number;
  cancel_requested: boolean;
  created_at: string;
  finished_at: string | null;
}
export interface RunEvent {
  seq: number;
  component: string;
  type: string;
  summary: string;
  at: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: string[];

  constructor(status: number, code: string, message: string, fields: string[]) {
    super(message);
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

interface Options {
  method?: "POST" | "DELETE";
  body?: unknown;
  csrf?: string;
  key?: string;
}

export async function call<T>(path: string, options: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.csrf) headers["X-CSRF-Token"] = options.csrf;
  if (options.key) headers["Idempotency-Key"] = options.key;
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? null : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(0, "unreachable", "The API is not reachable.", []);
  }
  if (response.status === 204) return undefined as T;
  const body = (await response.json().catch(() => null)) as
    | (T & { error?: { code: string; message: string; fields: string[] } })
    | null;
  if (!response.ok || body === null) {
    const error = body?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "unexpected",
      error?.message ?? "The API gave an unexpected answer.",
      error?.fields ?? [],
    );
  }
  return body;
}

/** null means signed out. Any other failure stays an error, so an outage is not a sign-out. */
export const sessionQuery = queryOptions({
  queryKey: ["session"],
  queryFn: async (): Promise<Session | null> => {
    try {
      return await call<Session>("/session");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return null;
      throw error;
    }
  },
  retry: false,
  staleTime: 60_000,
});

export const isActive = (status: RunStatus) =>
  status === "queued" || status === "running" || status === "waiting_approval";
