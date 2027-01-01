import type { Booking, Day, Table } from "../lib/api";
import { money, type Order, sum } from "../lib/orders";
import { clock, hourMarks, place } from "../lib/time";

const percent = (part: number) => `${(part * 100).toFixed(3)}%`;

export const SOURCE = { phone: "Phone agent", browser: "Web call", staff: "Staff" } as const;

export function Board({
  tables,
  data,
  fresh,
  orders,
  onOpen,
}: {
  tables: Table[];
  data: Day | null;
  fresh: ReadonlySet<number>;
  /** The open orders at the tables, to show which table still has to pay. */
  orders: Order[];
  onOpen: (booking: Booking) => void;
}) {
  if (!data) return <div className="board empty" aria-busy="true" />;
  if (!data.opens || !data.closes) {
    return <div className="board empty">The restaurant is closed on this day.</div>;
  }
  const { opens, closes } = data;
  const marks = hourMarks(opens, closes);
  const confirmed = data.bookings.filter((booking) => booking.status === "confirmed");
  // A table that was removed from the config can still have bookings, so it keeps its row.
  const removed = [...new Set(confirmed.map((booking) => booking.table_name))].filter(
    (name) => !tables.some((table) => table.name === name),
  );
  const unpaid = (name: string) =>
    sum(orders.filter((order) => order.table_name === name && !order.paid_at));
  const rows = [...tables, ...removed.map((name) => ({ name, seats: 0, area: "Removed" }))];

  return (
    <div className="board" tabIndex={0} role="group" aria-label="Tables by time">
      <div className="grid">
        <div className="row hours" aria-hidden="true">
          <span />
          <div className="track">
            {marks.map((mark) => (
              <span key={mark.label} style={{ left: percent(mark.at) }}>
                {mark.label}
              </span>
            ))}
          </div>
        </div>
        {rows.map((table) => (
          <div className="row" key={table.name}>
            <div className="table-name">
              <b>{table.name}</b>
              <small>
                {table.seats ? `${table.seats} seats, ` : ""}
                {table.area}
              </small>
              {unpaid(table.name) > 0 && <small className="bill">Bill {money(unpaid(table.name))}</small>}
            </div>
            <div className="track">
              {marks.map((mark) => (
                <i key={mark.label} style={{ left: percent(mark.at) }} />
              ))}
              {confirmed
                .filter((booking) => booking.table_name === table.name)
                .map((booking) => {
                  const spot = place(opens, closes, booking.starts_at, booking.ends_at);
                  return (
                    <button
                      key={booking.id}
                      className={`ticket ${booking.source}${fresh.has(booking.id) ? " fresh" : ""}`}
                      style={{ left: percent(spot.left), width: percent(spot.width) }}
                      onClick={() => onOpen(booking)}
                      title={`${booking.guest_name}, ${SOURCE[booking.source]}`}
                    >
                      <b>{booking.guest_name}</b>
                      <small>
                        {clock(booking.starts_at)}, {booking.party_size}{" "}
                        {booking.party_size === 1 ? "guest" : "guests"}
                        {booking.notes && <span aria-label="has a note"> ✎</span>}
                      </small>
                    </button>
                  );
                })}
            </div>
          </div>
        ))}
      </div>
      <p className="key">
        <span className="phone">Phone agent</span>
        <span className="browser">Web call</span>
        <span className="staff">Staff</span>
      </p>
    </div>
  );
}
