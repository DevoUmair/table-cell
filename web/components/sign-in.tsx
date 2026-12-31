import { type FormEvent, useState } from "react";

import { api } from "../lib/api";

export function SignIn({
  title = "Bookings",
  onSignedIn,
}: {
  title?: string;
  onSignedIn: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = String(new FormData(event.currentTarget).get("password"));
    setBusy(true);
    setError("");
    try {
      await api.signIn(password);
      onSignedIn();
    } catch (problem) {
      setError((problem as Error).message);
      setBusy(false);
    }
  }

  return (
    <main className="centre">
      <form className="card" onSubmit={submit}>
        <h1>{title}</h1>
        <label>
          Staff password
          <input name="password" type="password" autoComplete="current-password" required autoFocus />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>
          Sign in
        </button>
      </form>
    </main>
  );
}
