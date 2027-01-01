import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, type Branch, type Call, type Menu, type Message, type Restaurant } from "../lib/api";
import { isOpen, KIND, type Order, who } from "../lib/orders";
import { ring } from "../lib/ring";
import { CustomersView } from "./customers-view";
import { CallList, MessageList } from "./lists";
import { MenuView } from "./menu-view";
import { OrdersView } from "./orders-view";
import { RegisterView } from "./register-view";
import { SalesView } from "./sales-view";
import { TablesView } from "./tables-view";

const TABS = {
  orders: "Orders",
  register: "New order",
  tables: "Tables",
  customers: "Customers",
  menu: "Menu",
  sales: "Sales",
  calls: "Calls",
} as const;
type Tab = keyof typeof TABS;

/** What every view gets: the branch it shows, and a way to run something that can fail. */
export type Shared = {
  restaurant: Restaurant;
  branch: Branch;
  guard: (work: () => Promise<void>) => Promise<void>;
};

const readTab = (): Tab => {
  const name = window.location.hash.slice(1);
  return name in TABS ? (name as Tab) : "orders";
};

export function Desk({
  restaurant,
  onSignedOut,
}: {
  restaurant: Restaurant;
  onSignedOut: () => void;
}) {
  const [tab, setTab] = useState<Tab>(readTab);
  const [branchId, setBranchId] = useState(() => remembered("branch") ?? "");
  const branch = restaurant.branches.find(({ id }) => id === branchId) ?? restaurant.branches[0]!;
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [calls, setCalls] = useState<Call[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  // Counts the changes of a kind, so that a view knows when to load again.
  const [changes, setChanges] = useState<Record<string, number>>({});
  const [fresh, setFresh] = useState<ReadonlySet<number>>(new Set());
  const [news, setNews] = useState("");
  const [problem, setProblem] = useState("");
  const [live, setLive] = useState(false);
  const [sound, setSound] = useState(() => remembered("sound") !== "off");
  // Orders already seen, per branch, to notice the ones that arrive while the page is open.
  const seen = useRef<{ branch: string; ids: Set<number> } | null>(null);
  const now = useRef({ branch: branch.id, sound });
  now.current = { branch: branch.id, sound };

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

  const announce = useCallback((words: string) => {
    setNews(words);
    if (now.current.sound) ring();
  }, []);

  const loadOrders = useCallback(
    () =>
      guard(async () => {
        const wanted = now.current.branch;
        const next = await api.orders(wanted);
        // The person may have moved to another branch while this one was loading.
        if (wanted !== now.current.branch) return;
        const known = seen.current?.branch === wanted ? seen.current.ids : null;
        seen.current = { branch: wanted, ids: new Set(next.map(({ id }) => id)) };
        setOrders(next);
        const added = known ? next.filter((order) => !known.has(order.id)) : [];
        const latest = added.filter((order) => order.source !== "staff").at(-1);
        if (added.length) setFresh(new Set(added.map(({ id }) => id)));
        if (latest) announce(`New order: ${who(latest)}, ${KIND[latest.kind].toLowerCase()}`);
      }),
    [guard, announce],
  );
  const loadCalls = useCallback(() => guard(async () => setCalls(await api.calls())), [guard]);
  const loadMessages = useCallback(
    () => guard(async () => setMessages(await api.messages())),
    [guard],
  );

  useEffect(() => {
    setOrders(null);
    void loadOrders();
  }, [branch.id, loadOrders]);
  useEffect(() => {
    void guard(async () => setMenu(await api.menu()));
    void loadCalls();
    void loadMessages();
  }, [guard, loadCalls, loadMessages]);

  useEffect(() => {
    const events = new EventSource("/api/events");
    events.onopen = () => setLive(true);
    events.onerror = () => setLive(false);
    events.onmessage = ({ data: changed }) => {
      if (changed === "calls") void loadCalls();
      else if (changed === "staff_messages") void loadMessages();
      else if (changed === "orders") void loadOrders();
      setChanges((before) => ({ ...before, [changed]: (before[changed] ?? 0) + 1 }));
    };
    return () => events.close();
  }, [loadOrders, loadCalls, loadMessages]);

  useEffect(() => {
    if (!news) return;
    const timer = setTimeout(() => setNews(""), 8000);
    return () => clearTimeout(timer);
  }, [news]);
  useEffect(() => {
    if (!fresh.size) return;
    const timer = setTimeout(() => setFresh(new Set()), 8000);
    return () => clearTimeout(timer);
  }, [fresh]);

  useEffect(() => {
    const follow = () => setTab(readTab());
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  const waiting = orders?.filter((order) => order.status === "new").length ?? 0;
  const toCall = messages.filter((message) => !message.done_at).length;
  const badges: Partial<Record<Tab, number>> = { orders: waiting, calls: toCall };
  const shared: Shared = { restaurant, branch, guard };

  return (
    <>
      <header className="bar">
        <strong>{restaurant.name}</strong>
        {restaurant.branches.length > 1 && (
          <select
            aria-label="Branch"
            value={branch.id}
            onChange={({ target }) => {
              setBranchId(target.value);
              remember("branch", target.value);
            }}
          >
            {restaurant.branches.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        )}
        <span className={live ? "live on" : "live"}>{live ? "Live" : "Reconnecting"}</span>
        <button
          className="quiet"
          aria-pressed={sound}
          title="A short sound for a new order or booking from a guest"
          onClick={() => {
            setSound(!sound);
            remember("sound", sound ? "off" : "on");
            if (!sound) ring();
          }}
        >
          Sound {sound ? "on" : "off"}
        </button>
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
      <nav className="tabs" aria-label="Sections">
        {(Object.keys(TABS) as Tab[]).map((name) => (
          <a key={name} href={`#${name}`} aria-current={tab === name ? "page" : undefined}>
            {TABS[name]}
            {!!badges[name] && <b>{badges[name]}</b>}
          </a>
        ))}
      </nav>

      <main className={tab === "calls" ? "desk split" : "desk"}>
        {problem && <p className="error" role="alert">{problem}</p>}
        {tab === "orders" && (
          <OrdersView {...shared} orders={orders} fresh={fresh} onChanged={loadOrders} />
        )}
        {tab === "register" && (
          <RegisterView
            {...shared}
            key={branch.id}
            menu={menu}
            orders={orders}
            changed={changes.sold_out ?? 0}
            onPlaced={(order) => {
              // Known already, so that it is not announced to the person who typed it.
              seen.current?.ids.add(order.id);
              setNews(`Sent to the kitchen: ${who(order) || order.code}`);
              void loadOrders();
            }}
          />
        )}
        {tab === "tables" && (
          <TablesView
            {...shared}
            key={branch.id}
            orders={orders?.filter((order) => isOpen(order) && order.kind === "table") ?? []}
            changed={changes.bookings ?? 0}
            onNews={announce}
          />
        )}
        {tab === "customers" && (
          <CustomersView
            {...shared}
            changed={(changes.bookings ?? 0) + (changes.orders ?? 0)}
          />
        )}
        {tab === "menu" && (
          <MenuView {...shared} menu={menu} changed={changes.sold_out ?? 0} />
        )}
        {tab === "sales" && (
          <SalesView {...shared} key={branch.id} changed={changes.orders ?? 0} />
        )}
        {tab === "calls" && (
          <>
            <MessageList
              messages={messages}
              timezone={restaurant.timezone}
              onDone={(id) => guard(async () => {
                await api.messageDone(id);
                await loadMessages();
              })}
            />
            <CallList calls={calls} timezone={restaurant.timezone} />
          </>
        )}
      </main>

      <p className={news ? "toast shown" : "toast"} role="status">
        {news}
      </p>
    </>
  );
}

// Some browsers refuse to store anything. The page then starts with the first branch.
function remembered(name: string): string | null {
  try {
    return localStorage.getItem(`tablecell.${name}`);
  } catch {
    return null;
  }
}

function remember(name: string, value: string) {
  try {
    localStorage.setItem(`tablecell.${name}`, value);
  } catch {
    // Nothing to do: it is only a convenience.
  }
}
