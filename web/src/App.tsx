import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { NavLink, Route, Routes } from "react-router";
import { call, sessionQuery, type Session } from "./api";
import { Approvals } from "./Approvals";
import { IncidentPage } from "./IncidentPage";
import { CommandCenter, NewIncident } from "./Incidents";
import { Login } from "./Login";
import { Memory } from "./Memory";
import { SystemStatus } from "./Status";
import { Problem } from "./ui";

function SignedIn({ children }: { children: (session: Session) => ReactNode }) {
  const session = useQuery(sessionQuery);
  if (session.isPending) return <p>Loading…</p>;
  if (session.isError) return <Problem error={session.error} />;
  return session.data ? children(session.data) : <Login />;
}

function Account() {
  const client = useQueryClient();
  const { data: session } = useQuery(sessionQuery);
  const logout = useMutation({
    mutationFn: (csrf: string) => call("/session", { method: "DELETE", csrf }),
    onSuccess: () => {
      // Update the session in place: clearing it would leave the open page showing old data.
      client.setQueryData(["session"], null);
      // Nothing one person loaded may stay in memory for the next.
      client.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
    },
  });
  if (!session) return null;
  return (
    <div className="account">
      <span className="muted">
        {session.email} · {session.tenant}
      </span>
      <button disabled={logout.isPending} onClick={() => logout.mutate(session.csrf_token)}>
        Sign out
      </button>
    </div>
  );
}

export function App() {
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header>
        <span className="brand">OpsMind AI</span>
        <nav aria-label="Main">
          <NavLink to="/" end>
            Command center
          </NavLink>
          <NavLink to="/approvals">Approvals</NavLink>
          <NavLink to="/memory">Reviewed incidents</NavLink>
          <NavLink to="/status">System status</NavLink>
        </nav>
        <Account />
      </header>
      <main id="main">
        <Routes>
          <Route path="/" element={<SignedIn>{(s) => <CommandCenter session={s} />}</SignedIn>} />
          <Route
            path="/incidents/new"
            element={<SignedIn>{(s) => <NewIncident session={s} />}</SignedIn>}
          />
          <Route
            path="/incidents/:id"
            element={<SignedIn>{(s) => <IncidentPage session={s} />}</SignedIn>}
          />
          <Route
            path="/approvals"
            element={<SignedIn>{(s) => <Approvals session={s} />}</SignedIn>}
          />
          <Route path="/memory" element={<SignedIn>{(s) => <Memory session={s} />}</SignedIn>} />
          <Route path="/status" element={<SystemStatus />} />
          <Route path="*" element={<h1>Page not found</h1>} />
        </Routes>
      </main>
    </>
  );
}
