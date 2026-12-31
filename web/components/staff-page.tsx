"use client";

import { useCallback, useEffect, useState } from "react";

import { Desk } from "./desk";
import { SignIn } from "./sign-in";
import { api, ApiError, type Restaurant } from "../lib/api";

type State = { kind: "loading" } | { kind: "signed-out" } | { kind: "error"; message: string }
  | { kind: "ready"; restaurant: Restaurant };

/** The page for the restaurant, behind the staff password. */
export function StaffPage() {
  const [state, setState] = useState<State>({ kind: "loading" });

  const load = useCallback(async () => {
    try {
      setState({ kind: "ready", restaurant: await api.restaurant() });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) setState({ kind: "signed-out" });
      else setState({ kind: "error", message: (error as Error).message });
    }
  }, []);

  useEffect(() => void load(), [load]);

  switch (state.kind) {
    case "loading":
      return <main className="centre" aria-busy="true" />;
    case "signed-out":
      return <SignIn onSignedIn={load} />;
    case "error":
      return (
        <main className="centre">
          <div className="card">
            <h1>Bookings did not load</h1>
            <p>{state.message}</p>
            <button className="primary" onClick={load}>
              Try again
            </button>
          </div>
        </main>
      );
    case "ready":
      return (
        <Desk restaurant={state.restaurant} onSignedOut={() => setState({ kind: "signed-out" })} />
      );
  }
}
