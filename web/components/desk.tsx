import { useCallback, useEffect, useRef, useState } from "react";

import {
  api,
  ApiError,
  type Booking,
  type Call,
  type Day,
  type Message,
  type Restaurant,
} from "../lib/api";
import { addDays, clock, longDate } from "../lib/time";
import { Board } from "./board";
import { BookingDialog } from "./booking-dialog";
import { CallList, MessageList } from "./lists";

export type Editing = { booking?: Booking };

export function Desk({
  restaurant,
  onSignedOut,
}: {
  restaurant: Restaurant;
  onSignedOut: () => void;
}) {
  const [day, setDay] = useState(restaurant.today);
  const [data, setData] = useState<Day | null>(null);
  const [calls, setCalls] = useState<Call[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [fresh, setFresh] = useState<ReadonlySet<number>>(new Set());
  const [news, setNews] = useState("");
  const [problem, setProblem] = useState("");
  const [live, setLive] = useState(false);
  // Bookings already seen, per day, to notice the ones that arrive while the page is open.
  const seen = useRef<{ day: string; ids: Set<number> } | null>(null);

  const guard = useCallback(
    async (work: () => Promise<void>) => {
      try {
        await work();
        setProblem("");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) onSignedOut();
        else setProblem((error as Error).message);
      }
    },
    [onSignedOut],
  );

  const wanted = useRef(day);
  wanted.current = day;

  const loadDay = useCallback(
    () =>
      guard(async () => {
        const next = await api.day(wanted.current);
        // The person may have moved to another day while this one was loading.
        if (next.day !== wanted.current) return;
        const known = seen.current?.day === next.day ? seen.current.ids : null;
        const added = known ? next.bookings.filter((booking) => !known.has(booking.id)) : [];
        seen.current = { day: next.day, ids: new Set(next.bookings.map((booking) => booking.id)) };
        setData(next);
        const latest = added.at(-1);
        if (latest) {
          setFresh(new Set(added.map((booking) => booking.id)));
          setNews(
            `New booking: ${latest.guest_name}, ${latest.party_size} at ${clock(latest.starts_at)}`,
          );
        }
      }),
    [guard],
  );
  const loadCalls = useCallback(() => guard(async () => setCalls(await api.calls())), [guard]);
  const loadMessages = useCallback(
    () => guard(async () => setMessages(await api.messages())),
    [guard],
  );

  useEffect(() => void loadDay(), [day, loadDay]);
  useEffect(() => {
    void loadCalls();
    void loadMessages();
  }, [loadCalls, loadMessages]);

  useEffect(() => {
    const events = new EventSource("/api/events");
    events.onopen = () => setLive(true);
    events.onerror = () => setLive(false);
    events.onmessage = ({ data: changed }) => {
      if (changed === "calls") void loadCalls();
      else if (changed === "staff_messages") void loadMessages();
      else void loadDay();
    };
    return () => events.close();
  }, [loadDay, loadCalls, loadMessages]);

  useEffect(() => {
    if (!news) return;
    const timer = setTimeout(() => {
      setNews("");
      setFresh(new Set());
    }, 8000);
    return () => clearTimeout(timer);
  }, [news]);

  const shown = data?.day === day ? data : null;
  const confirmed = shown?.bookings.filter((booking) => booking.status === "confirmed") ?? [];
  const guests = confirmed.reduce((sum, booking) => sum + booking.party_size, 0);

  return (
    <>
      <header className="bar">
        <strong>{restaurant.name}</strong>
        <span className={live ? "live on" : "live"}>{live ? "Live" : "Reconnecting"}</span>
        <a className="button" href="/" target="_blank">
          Open call page
        </a>
        <a className="button" href="/benchmark">
          Benchmark
        </a>
        <button
          className="quiet"
          onClick={() => guard(async () => {
            await api.signOut();
            onSignedOut();
          })}
        >
          Sign out
        </button>
      </header>

      <main className="desk">
        <section className="day" aria-label="Day">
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
              <button onClick={() => setDay(restaurant.today)} disabled={day === restaurant.today}>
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
          {problem && <p className="error" role="alert">{problem}</p>}
          <Board
            tables={restaurant.tables}
            data={shown}
            fresh={fresh}
            onOpen={(booking) => setEditing({ booking })}
          />
        </section>

        <MessageList
          messages={messages}
          timezone={restaurant.timezone}
          onDone={(id) => guard(async () => {
            await api.messageDone(id);
            await loadMessages();
          })}
        />
        <CallList calls={calls} timezone={restaurant.timezone} />
      </main>

      <p className={news ? "toast shown" : "toast"} role="status">
        {news}
      </p>

      {editing && (
        <BookingDialog
          key={editing.booking?.id ?? "new"}
          restaurant={restaurant}
          day={day}
          booking={editing.booking}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void loadDay();
          }}
        />
      )}
    </>
  );
}
