import { type FormEvent, useEffect, useRef, useState } from "react";

import { api, type Booking, type Branch } from "../lib/api";
import { clock } from "../lib/time";
import { SOURCE } from "./board";

export function BookingDialog({
  branch,
  day: firstDay,
  booking,
  onClose,
  onSaved,
}: {
  branch: Branch;
  day: string;
  booking?: Booking;
  onClose: () => void;
  onSaved: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [day, setDay] = useState(firstDay);
  const [party, setParty] = useState(booking?.party_size ?? 2);
  const [free, setFree] = useState<string[] | null>(null);
  const [startsAt, setStartsAt] = useState(booking?.starts_at ?? "");
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => dialog.current?.showModal(), []);

  useEffect(() => {
    let current = true;
    setFree(null);
    if (!day) return;
    api.free(day, party, branch.id, booking?.id).then(
      (slots) => {
        if (!current) return;
        setFree(slots);
        setStartsAt((chosen) => {
          // Keep the same clock time on another day when it is free there too.
          const same = slots.find((slot) => clock(slot) === clock(chosen));
          return same ?? slots[0] ?? "";
        });
      },
      (problem: Error) => current && setError(problem.message),
    );
    return () => {
      current = false;
    };
  }, [day, party, branch.id, booking?.id]);

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await work();
      onSaved();
    } catch (problem) {
      setError((problem as Error).message);
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const when = { party_size: party, starts_at: startsAt };
    void run(() =>
      booking
        ? api.change(booking.id, when)
        : api.create({
            ...when,
            branch: branch.id,
            guest_name: String(form.get("guest_name")),
            phone: String(form.get("phone")).trim() || null,
            notes: String(form.get("notes")),
          }),
    );
  }

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="dialog-title">
      <form onSubmit={submit}>
        <h2 id="dialog-title">{booking ? booking.guest_name : "New booking"}</h2>
        {booking ? (
          <dl>
            <dt>Code</dt>
            <dd>{booking.code}</dd>
            <dt>Table</dt>
            <dd>{booking.table_name}</dd>
            <dt>Phone</dt>
            <dd>{booking.phone ? <a href={`tel:${booking.phone}`}>{booking.phone}</a> : "None"}</dd>
            <dt>Made by</dt>
            <dd>{SOURCE[booking.source]}</dd>
            {booking.notes && (
              <>
                <dt>Note</dt>
                <dd>{booking.notes}</dd>
              </>
            )}
          </dl>
        ) : (
          <>
            <label>
              Name
              <input name="guest_name" maxLength={80} required autoFocus autoComplete="off" />
            </label>
            <label>
              Phone (optional)
              <input name="phone" type="tel" maxLength={30} autoComplete="off" />
            </label>
          </>
        )}
        <div className="columns">
          <label>
            Date
            <input
              type="date"
              value={day}
              min={branch.today}
              required
              onChange={(event) => setDay(event.target.value)}
            />
          </label>
          <label>
            People
            <input
              type="number"
              min={1}
              max={branch.largest_table}
              value={party || ""}
              required
              onChange={(event) => setParty(event.target.valueAsNumber || 0)}
            />
          </label>
          <label>
            Time
            <select
              value={startsAt}
              required
              disabled={!free?.length}
              onChange={(event) => setStartsAt(event.target.value)}
            >
              {free?.length ? (
                free.map((slot) => (
                  <option key={slot} value={slot}>
                    {clock(slot)}
                  </option>
                ))
              ) : (
                <option value="">{free ? "None free" : "Checking"}</option>
              )}
            </select>
          </label>
        </div>
        {!booking && (
          <label>
            Note (optional)
            <input name="notes" maxLength={300} autoComplete="off" />
          </label>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <button type="button" className="quiet" onClick={() => dialog.current?.close()}>
            Close
          </button>
          {booking &&
            (cancelling ? (
              <button
                type="button"
                className="danger"
                disabled={busy}
                onClick={() => run(() => api.cancel(booking.id))}
              >
                Yes, cancel it
              </button>
            ) : (
              <button type="button" onClick={() => setCancelling(true)}>
                Cancel booking
              </button>
            ))}
          <button className="primary" disabled={busy || !free?.length}>
            {booking ? "Save change" : "Save booking"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
