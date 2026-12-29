import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { ApiError, call, type Session } from "./api";
import { Field, Problem } from "./ui";

export function Login() {
  const client = useQueryClient();
  const [needsTenant, setNeedsTenant] = useState(false);
  const login = useMutation({
    mutationFn: (body: Record<string, string>) =>
      call<Session>("/session", { method: "POST", body }),
    onSuccess: (session) => client.setQueryData(["session"], session),
    onError: (error) => {
      if (error instanceof ApiError && error.code === "choose_tenant") setNeedsTenant(true);
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate(Object.fromEntries([...form].map(([name, value]) => [name, String(value)])));
  }

  return (
    <form className="panel narrow" onSubmit={submit}>
      <h1>Sign in</h1>
      {login.isError && <Problem error={login.error} />}
      <Field label="Email">
        <input name="email" type="email" autoComplete="username" required />
      </Field>
      <Field label="Password">
        <input name="password" type="password" autoComplete="current-password" required />
      </Field>
      {needsTenant && (
        <Field label="Organisation">
          <input name="tenant" required />
        </Field>
      )}
      <button className="primary" disabled={login.isPending}>
        {login.isPending ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
