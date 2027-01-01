import { useCallback, useEffect, useRef, useState } from "react";

import { api, type Booking, type Day } from "../lib/api";
import type { Order } from "../lib/orders";
import { addDays, clock, longDate } from "../lib/time";
import { Board } from "./board";
import { BookingDialog } from "./booking-dialog";
import type { Shared } from "./desk";

/** The bookings of a day at one branch, table by table. */
export function TablesView({
  branch,
  guard,
  orders,
  changed,
  onNews,
}: Shared & { orders: Order[]; changed: number; onNews: (words: string) => void }) {
  const [day, setDay] = useState(branch.today);
  const [data, setData] = useState<Day | null>(null);
  const [editing, setEditing] = useState<{ booking?: Booking } | null>(null);
  const [fresh, setFresh] = useState<ReadonlySet<number>>(new Set());
  // Bookings already seen, per day, to notice the ones that arrive while the page is open.
  const seen = useRef<{ day: string; ids: Set<number> } | null>(null);
  const wanted = useRef(day);
  wanted.current = day;

  const load = useCallback(
    () =>
      guard(async () => {
        const next = await api.day(wanted.current, branch.id);
        // The person may have moved to another day while this one was loading.
        if (next.day !== wanted.current) return;
        const known = seen.current?.day === next.day ? seen.current.ids : null;
        const added = known ? next.bookings.filter((booking) => !known.has(booking.id)) : [];
        seen.current = { day: next.day, ids: new Set(next.bookings.map(({ id }) => id)) };
        setData(next);
        if (added.length) setFresh(new Set(added.map(({ id }) => id)));
        const latest = added.filter((booking) => booking.source !== "staff").at(-1);
        if (latest) {
          onNews(
            `New booking: ${latest.guest_name}, ${latest.party_size} at ${clock(latest.starts_at)}`,
          );
        }
      }),
    [guard, branch.id, onNews],
  );
  useEffect(() => void load(), [day, changed, load]);

  const shown = data?.day === day ? data : null;
  const confirmed = shown?.bookings.filter((booking) => booking.status === "confirmed") ?? [];
  const guests = confirmed.reduce((sum, booking) => sum + booking.party_size, 0);

  return (
    <section aria-label="Tables">
      <div className="day-head">
        <h1>{longDate(day)}</h1>
        <p>
          {confirmed.length} {confirmed.length === 1 ? "booking" : "bookings"}, {guests}{" "}
          {guests === 1 ? "guest" : "guests"}
        </p>
        <div className="day-nav">
          <button onClick={() => setDay(addDays(day, -1))} aria-label="Day before">
            ‹
          </button>
          <button onClick={() => setDay(branch.today)} disabled={day === branch.today}>
            Today
          </button>
          <button onClick={() => setDay(addDays(day, 1))} aria-label="Next day">
            ›
          </button>
          <button className="primary" onClick={() => setEditing({})} disabled={!shown?.opens}>
            Add booking
          </button>
        </div>
      </div>
      <Board
        tables={branch.tables}
        data={shown}
        fresh={fresh}
        orders={day === branch.today ? orders : []}
        onOpen={(booking) => setEditing({ booking })}
      />
      {editing && (
        <BookingDialog
          key={editing.booking?.id ?? "new"}
          branch={branch}
          day={day}
          booking={editing.booking}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void load();
          }}
        />
      )}
    </section>
  );
}
