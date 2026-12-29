import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { call, type Dataset, type Incident, type Service, type Session } from "./api";
import { Field, Problem, RunBadge, Utc } from "./ui";

interface Page {
  items: Incident[];
  next_cursor: string | null;
}

export function CommandCenter({ session }: { session: Session }) {
  const [service, setService] = useState("");
  const [severity, setSeverity] = useState("");
  const services = useQuery({ queryKey: ["services"], queryFn: () => call<Service[]>("/services") });
  const incidents = useInfiniteQuery({
    queryKey: ["incidents", service, severity],
    queryFn: ({ pageParam }) => {
      const search = new URLSearchParams();
      if (pageParam) search.set("cursor", pageParam);
      if (service) search.set("service_id", service);
      if (severity) search.set("severity", severity);
      return call<Page>(`/incidents${search.size ? `?${search.toString()}` : ""}`);
    },
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: 10_000,
  });
  const rows = incidents.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <>
      <div className="title">
        <h1>Command center</h1>
        {session.roles.includes("investigator") && (
          <Link className="button primary" to="/incidents/new">
            New incident
          </Link>
        )}
      </div>
      {(rows.length > 0 || service || severity) && (
        <div className="row filters">
          <Field label="Service">
            <select value={service} onChange={(event) => setService(event.target.value)}>
              <option value="">All services</option>
              {services.data?.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Severity">
            <select value={severity} onChange={(event) => setSeverity(event.target.value)}>
              <option value="">All severities</option>
              {["sev1", "sev2", "sev3", "sev4"].map((item) => (
                <option key={item} value={item}>
                  {item.toUpperCase()}
                </option>
              ))}
            </select>
          </Field>
        </div>
      )}
      {incidents.isError && <Problem error={incidents.error} />}
      {incidents.isPending && <p>Loading…</p>}
      {incidents.isSuccess && rows.length === 0 && (
        <section className="panel empty">
          <h2>{service || severity ? "Nothing matches these filters" : "No incidents yet"}</h2>
          <p>{service || severity ? "Choose others to see more." : "Incidents your team creates will appear here."}</p>
        </section>
      )}
      {rows.length > 0 && (
        <div className="panel scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Incident</th>
                <th scope="col">Service</th>
                <th scope="col">Reported severity</th>
                <th scope="col">Latest run</th>
                <th scope="col">Created</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((incident) => (
                <tr key={incident.id}>
                  <td>
                    <Link to={`/incidents/${incident.id}`}>{incident.title}</Link>
                  </td>
                  <td>{incident.service}</td>
                  <td>{incident.reported_severity.toUpperCase()}</td>
                  <td>
                    <RunBadge status={incident.latest_run_status} />
                  </td>
                  <td>
                    <Utc value={incident.created_at} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {incidents.hasNextPage && (
        <button onClick={() => void incidents.fetchNextPage()}>Show older</button>
      )}
    </>
  );
}

const utcInput = (date: Date) => date.toISOString().slice(0, 16);

export function NewIncident({ session }: { session: Session }) {
  const navigate = useNavigate();
  const client = useQueryClient();
  // One key per form, so a double click or a retry cannot create two incidents.
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [now] = useState(() => new Date());
  const services = useQuery({
    queryKey: ["services"],
    queryFn: () => call<Service[]>("/services"),
  });
  const datasets = useQuery({
    queryKey: ["datasets"],
    queryFn: () => call<Dataset[]>("/datasets"),
  });
  const [datasetId, setDatasetId] = useState("");
  const dataset = datasets.data?.find((item) => item.id === datasetId);
  const create = useMutation({
    mutationFn: (body: Record<string, string>) =>
      call<Incident>("/incidents", { method: "POST", body, csrf: session.csrf_token, key }),
    onSuccess: async (incident) => {
      await client.invalidateQueries({ queryKey: ["incidents"] });
      await navigate(`/incidents/${incident.id}`);
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "");
    create.mutate({
      ...(datasetId && { snapshot_id: datasetId }),
      service_id: text("service_id"),
      title: text("title"),
      description: text("description"),
      reported_severity: text("reported_severity"),
      window_start: `${text("window_start")}:00Z`,
      window_end: `${text("window_end")}:00Z`,
    });
  }

  return (
    <form className="panel form" onSubmit={submit} onChange={() => setKey(crypto.randomUUID())}>
      <h1>New incident</h1>
      <p className="banner">Simulation: investigations use synthetic data, not real systems.</p>
      {create.isError && <Problem error={create.error} />}
      {services.isError && <Problem error={services.error} />}
      {datasets.isError && <Problem error={datasets.error} />}
      <Field label="Synthetic dataset">
        <select value={datasetId} onChange={(event) => setDatasetId(event.target.value)}>
          <option value="">None (queue check only)</option>
          {datasets.data?.map((item) => (
            <option key={item.id} value={item.id}>
              {item.code}: {item.service}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Title">
        <input name="title" maxLength={200} required />
      </Field>
      <Field label="What is happening?">
        <textarea
          name="description"
          rows={4}
          maxLength={4000}
          required
          key={`d-${datasetId}`}
          defaultValue={dataset?.reported_symptoms}
          placeholder="For example: the API returns 500s and latency increased."
        />
      </Field>
      <div className="row">
        <Field label="Service">
          <select
            name="service_id"
            required
            key={`s-${datasetId}-${String(services.isSuccess)}`}
            defaultValue={dataset?.service_id}
          >
            {services.data?.map((service) => (
              <option key={service.id} value={service.id}>
                {service.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Reported severity">
          <select name="reported_severity" defaultValue="sev2">
            <option value="sev1">SEV1: critical</option>
            <option value="sev2">SEV2: major</option>
            <option value="sev3">SEV3: minor</option>
            <option value="sev4">SEV4: low</option>
          </select>
        </Field>
      </div>
      <div className="row">
        <Field label="Started (UTC)">
          <input
            name="window_start"
            type="datetime-local"
            required
            key={`f-${datasetId}`}
            defaultValue={
              dataset?.window_start.slice(0, 16) ?? utcInput(new Date(now.getTime() - 3_600_000))
            }
          />
        </Field>
        <Field label="Ended (UTC)">
          <input
            name="window_end"
            type="datetime-local"
            required
            key={`t-${datasetId}`}
            defaultValue={dataset?.window_end.slice(0, 16) ?? utcInput(now)}
          />
        </Field>
      </div>
      <button className="primary" disabled={create.isPending || !services.data?.length}>
        {create.isPending ? "Creating…" : "Create incident"}
      </button>
    </form>
  );
}
