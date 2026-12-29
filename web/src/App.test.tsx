import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import type { Run } from "./api";
import { App } from "./App";
import { EvidenceList } from "./Evidence";
import { Findings } from "./Findings";
import { mergeEvents } from "./IncidentPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(path: string) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function answer(status: number, body: unknown) {
  vi.stubGlobal("fetch", () => Promise.resolve(Response.json(body, { status })));
}

const SESSION = {
  user_id: "u",
  email: "ana@example.test",
  tenant: "Demo",
  roles: ["viewer"],
  csrf_token: "t",
};

function routes(answers: Record<string, unknown>) {
  vi.stubGlobal("fetch", (url: string) => {
    const path = url.replace("/api/v1", "");
    return Promise.resolve(
      path in answers
        ? Response.json(answers[path])
        : Response.json(
            { error: { code: "not_signed_in", message: "Sign in to continue.", fields: [] } },
            { status: 401 },
          ),
    );
  });
}

test("signed-out visitors see the sign-in form", async () => {
  routes({});
  open("/");
  expect(await screen.findByLabelText("Password")).toBeTruthy();
});

test("an outage is not shown as being signed out", async () => {
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("network")));
  open("/");
  expect(await screen.findByText("The API is not reachable.")).toBeTruthy();
  expect(screen.queryByLabelText("Password")).toBeNull();
});

test("a viewer sees the empty state but cannot create incidents", async () => {
  routes({ "/session": SESSION, "/incidents": { items: [], next_cursor: null } });
  open("/");
  expect(await screen.findByText("No incidents yet")).toBeTruthy();
  expect(screen.queryByText("New incident")).toBeNull();
});

test("signing out replaces the page with the sign-in form", async () => {
  routes({ "/session": SESSION, "/incidents": { items: [], next_cursor: null } });
  open("/");
  await screen.findByText("No incidents yet");
  vi.stubGlobal("fetch", () => Promise.resolve(new Response(null, { status: 204 })));
  fireEvent.click(screen.getByText("Sign out"));
  expect(await screen.findByLabelText("Password")).toBeTruthy();
  expect(screen.queryByText("No incidents yet")).toBeNull();
});

test("incident text is shown as text, never as HTML", async () => {
  const title = "<img src=x onerror=alert(1)>";
  const incident = {
    id: "1",
    title,
    service: "checkout-api",
    reported_severity: "sev2",
    created_at: "2026-01-01T10:00:00Z",
    latest_run_status: "completed",
  };
  routes({ "/session": SESSION, "/incidents": { items: [incident], next_cursor: null } });
  open("/");
  expect(await screen.findByText(title)).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
});

test("repeated events are dropped", () => {
  const event = (seq: number) => ({ seq, component: "", type: "", summary: "", at: "" });
  const merged = mergeEvents([event(1), event(2)], [event(2), event(3)]);
  expect(merged.map((item) => item.seq)).toEqual([1, 2, 3]);
});

test("a healthy system is shown as connected", async () => {
  answer(200, { status: "ready", database: "ok", database_schema: "current" });
  open("/status");
  expect(await screen.findByText("Connected")).toBeTruthy();
  expect(screen.queryByText("✕ Problem")).toBeNull();
});

test("a database outage is not shown as an API outage", async () => {
  answer(503, { status: "not_ready", database: "unavailable", database_schema: "unknown" });
  open("/status");
  expect(await screen.findByText("Unavailable")).toBeTruthy();
  expect(screen.getByText("Responding")).toBeTruthy();
});

test("an unreachable API is reported", async () => {
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("network")));
  open("/status");
  expect(await screen.findByText("Not reachable")).toBeTruthy();
  expect(screen.queryByText("Connected")).toBeNull();
});

test("a missing AI key is shown as not set up", async () => {
  routes({
    "/session": SESSION,
    "/health/ready": { status: "ready", database: "ok", database_schema: "current" },
    "/capabilities": {
      ai: { provider: "gemini", model: "gemini-helium", key_present: false },
      library: null,
    },
  });
  open("/status");
  expect(await screen.findByText(/Its key is missing/)).toBeTruthy();
  expect(screen.getAllByText("Not set up")).toHaveLength(2);
});

test("runbook text is quoted with its lines and never as HTML", async () => {
  const text = "1. Compare <b>both</b> revisions.";
  const item = {
    id: "e", number: 1, evidence_class: "guidance", tool: "search_docs",
    request: { query: "rollback" }, dataset: "SIM v1", fingerprint: "abc",
    collected_at: "2026-01-01T10:00:00Z",
    result: {
      status: "ok", gaps: [], truncated: false, notes: [], error_code: null,
      data: {
        kind: "passages", path: "lexical_only", reranking_model: null,
        passages: [
          { id: "p", document: "release", version: 2, heading: "Steps", start_line: 4, end_line: 9, text },
        ],
      },
    },
  };
  routes({ "/runs/r/evidence": [item] });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EvidenceList run={{ id: "r", last_seq: 1, status: "completed" } as Run} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(text)).toBeTruthy();
  expect(screen.getByText("release v2, lines 4–9")).toBeTruthy();
  expect(screen.getByText(/by words only/)).toBeTruthy();
});

test("findings show rejected claims and link valid ones to their evidence", async () => {
  const claim = {
    label: "H1C1", statement: "Errors rose.", evidence: "E1", quote: "error_rate", relation: "supports",
    problems: [], review: "supported", review_reason: "It says so.",
  };
  const invented = {
    ...claim, label: "H1C2", statement: "Disks failed.", evidence: "E9", review: null,
    problems: ["The evidence it names does not exist."],
  };
  const report = {
    stage: "final", reported: "Slow.", recovery: "not_attempted", timeline: [],
    diagnosis: "inconclusive", confidence: "tentative", summary: "Unclear.", impact: [], gaps: [],
    hypotheses: [
      { label: "H1", title: "Small pool", mechanism: "Waiting.", claims: [claim, invented], missing: [],
        confidence: "tentative", reasons: ["All its support comes from one source."] },
    ],
    recommendations: [], warnings: [], limitations: ["The data is synthetic."],
    usage: { calls: 2, unknown_calls: 1, input_tokens: 5, output_tokens: 5, models: ["gemini m"] },
  };
  routes({ "/runs/r/report": { version: 1, report }, "/runs/r/proposal": null, "/runs/r/evidence": [{ id: "abc", number: 1 }] });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Findings
        run={{ id: "r", last_seq: 1, status: "completed" } as Run}
        session={SESSION}
      />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("No cause established")).toBeTruthy();
  expect((await screen.findByRole("link", { name: "E1" })).getAttribute("href")).toBe("#evidence-abc");
  expect(screen.getByText("✕ Not used")).toBeTruthy();
  expect(screen.getByText("The evidence it names does not exist.")).toBeTruthy();
  expect(screen.getByText(/plus 1 calls of unknown size/)).toBeTruthy();
});

const PROPOSAL = {
  id: "p", run_id: "r", incident_id: "i", incident: "Checkout fails", version: 1, digest: "d",
  requested_by: "ana@example.test", created_at: "2026-01-01T10:00:00Z", expires_at: "2026-01-01T11:00:00Z",
  expired: false, waiting: true, decision: null, comment: null, decided_by: null, decided_at: null,
  outcome: null, reason: null, measured: null, recovery: "not_attempted",
  proposal: {
    service: "checkout-api", setting: "db.pool.max_connections", change_id: "chg-104",
    current_value: "10", new_value: "50", preconditions: [], expected_effect: "", risk: "",
    rollback: "", verification: "",
  },
};

test.each([
  [["viewer"], "bo@example.test", "Someone with the approver role has to decide."],
  [["approver"], "ana@example.test", "You started this investigation, so someone else has to decide."],
])("%s %s cannot decide", async (roles, email, reason) => {
  routes({ "/session": { ...SESSION, roles, email }, "/proposals": [PROPOSAL] });
  open("/approvals");
  expect(await screen.findByText(reason)).toBeTruthy();
  expect(screen.queryByText("Approve the simulated change")).toBeNull();
});

test("a decision names the version and digest that were shown", async () => {
  routes({ "/session": { ...SESSION, roles: ["approver"], email: "bo@example.test" }, "/proposals": [PROPOSAL] });
  open("/approvals");
  const button = await screen.findByText("Approve the simulated change");
  const sent: RequestInit[] = [];
  vi.stubGlobal("fetch", (_: string, init: RequestInit) => {
    if (init.method === "POST") sent.push(init);
    return Promise.resolve(Response.json(init.method === "POST" ? PROPOSAL : [PROPOSAL]));
  });
  fireEvent.click(button);
  await vi.waitFor(() => expect(sent).toHaveLength(1));
  expect(JSON.parse(sent[0]?.body as string)).toMatchObject({ decision: "approved", version: 1, digest: "d" });
});
