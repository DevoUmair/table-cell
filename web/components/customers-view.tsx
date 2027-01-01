import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { api, type CustomerHistory, type CustomerRow } from "../lib/api";
import { KIND, money } from "../lib/orders";
import { clock, longDate, stamp } from "../lib/time";
import type { Shared } from "./desk";
import { spaced } from "./orders-view";
import styles from "./pos.module.css";

/** Everyone who has booked or ordered, found by name or phone number. */
export function CustomersView({ restaurant, guard, changed }: Shared & { changed: number }) {
  const [search, setSearch] = useState("");
  const [found, setFound] = useState<CustomerRow[] | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [saved, setSaved] = useState(0);

  useEffect(() => {
    let current = true;
    const timer = setTimeout(
      () =>
        void guard(async () => {
          const next = await api.customers(search);
          if (current) setFound(next);
        }),
      search ? 250 : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [guard, search, changed, saved]);

  return (
    <section aria-label="Customers">
      <div className="day-head">
        <h1>Customers</h1>
        <p>At every branch. A guest is added with their first booking or order.</p>
        <input
          type="search"
          className={styles.search}
          placeholder="Name or phone number"
          aria-label="Name or phone number"
          value={search}
          onChange={({ target }) => setSearch(target.value)}
        />
      </div>
      <div className={`${styles.card} scroll`}>
        {found?.length === 0 ? (
          <p className="nothing">{search ? "Nobody has that name or number." : "Nobody yet."}</p>
        ) : (
          <table aria-busy={!found}>
            <thead>
              <tr>
                <th>Name</th>
                <th>Phone</th>
                <th className="number">Bookings</th>
                <th className="number">Orders</th>
                <th className="number">Spent, {restaurant.currency}</th>
                <th className="model">Last time</th>
                <th>Note of the staff</th>
              </tr>
            </thead>
            <tbody>
              {found?.map((guest) => (
                <tr key={guest.id}>
                  <td>
                    <button className="link" onClick={() => setOpenId(guest.id)}>
                      {guest.name}
                    </button>
                  </td>
                  <td>{guest.phone}</td>
                  <td className="number">{guest.bookings}</td>
                  <td className="number">{guest.orders}</td>
                  <td className="number">{money(guest.spent)}</td>
                  <td className="model">{stamp(guest.last_seen, restaurant.timezone)}</td>
                  <td>{guest.notes}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {openId !== null && (
        <CustomerDialog
          key={openId}
          id={openId}
          branches={new Map(restaurant.branches.map(({ id, name }) => [id, name]))}
          onClose={() => setOpenId(null)}
          onSaved={() => setSaved((count) => count + 1)}
        />
      )}
    </section>
  );
}

function CustomerDialog({
  id,
  branches,
  onClose,
  onSaved,
}: {
  id: number;
  branches: Map<string, string>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [guest, setGuest] = useState<CustomerHistory | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => dialog.current?.showModal(), []);
  const load = useCallback(
    () => api.customer(id).then(setGuest, (problem: Error) => setError(problem.message)),
    [id],
  );
  useEffect(() => void load(), [load]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name));
    setBusy(true);
    try {
      await api.changeCustomer(id, {
        name: text("name"),
        address: text("address"),
        notes: text("notes"),
      });
      onSaved();
      dialog.current?.close();
    } catch (problem) {
      setError((problem as Error).message);
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="customer-title" className={styles.wide}>
      <form onSubmit={save} aria-busy={!guest}>
        <h2 id="customer-title">{guest?.name ?? "Customer"}</h2>
        {guest && (
          <>
            <p>
              <a href={`tel:${guest.phone}`}>{guest.phone}</a>
            </p>
            <div className={styles.pair}>
              <label>
                Name
                <input name="name" defaultValue={guest.name} required maxLength={80} />
              </label>
              <label>
                Address
                <input name="address" defaultValue={guest.address} maxLength={200} />
              </label>
            </div>
            <label>
              Note for the staff. Guests never hear it.
              <input name="notes" defaultValue={guest.notes} maxLength={300} />
            </label>
            <History title="Orders" empty="No orders yet.">
              {guest.orders.map((order) => (
                <li key={order.id}>
                  <span>
                    {longDate(order.created_at.slice(0, 10))}, {KIND[order.kind].toLowerCase()},{" "}
                    {branches.get(order.branch) ?? order.branch}
                    <small>
                      {order.lines.map((line) => `${line.quantity} ${line.name}`).join(", ")}
                    </small>
                  </span>
                  <span className="number">
                    {order.status === "cancelled" ? "Cancelled" : money(order.total)}
                  </span>
                </li>
              ))}
            </History>
            <History title="Bookings" empty="No bookings yet.">
              {guest.bookings.map((booking) => (
                <li key={booking.id}>
                  <span>
                    {longDate(booking.starts_at.slice(0, 10))}, {clock(booking.starts_at)},{" "}
                    {branches.get(booking.branch) ?? booking.branch}
                    <small>
                      {booking.party_size} {booking.party_size === 1 ? "guest" : "guests"}, table{" "}
                      {booking.table_name}, code {spaced(booking.code)}
                    </small>
                  </span>
                  <span>{booking.status === "cancelled" && "Cancelled"}</span>
                </li>
              ))}
            </History>
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <button type="button" className="quiet" onClick={() => dialog.current?.close()}>
            Close
          </button>
          <button className="primary" disabled={busy || !guest}>
            Save
          </button>
        </div>
      </form>
    </dialog>
  );
}

function History({
  title,
  empty,
  children,
}: {
  title: string;
  empty: string;
  children: React.ReactNode[];
}) {
  return (
    <section className={styles.history}>
      <h3>{title}</h3>
      {children.length ? <ul>{children}</ul> : <p className="nothing">{empty}</p>}
    </section>
  );
}
