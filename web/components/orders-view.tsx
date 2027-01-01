import { useState } from "react";

import { api } from "../lib/api";
import {
  billOf,
  isOpen,
  KIND,
  minutesLeft,
  money,
  nextStep,
  type Order,
  type Payment,
  type Status,
  sum,
  waitsForMoney,
  who,
} from "../lib/orders";
import { clock } from "../lib/time";
import { useNow } from "../lib/use-now";
import type { Shared } from "./desk";
import { OrderDialog } from "./order-dialog";
import styles from "./pos.module.css";

const COLUMNS: { title: string; holds: Status[]; empty: string }[] = [
  { title: "New", holds: ["new"], empty: "Orders from guests wait here until you accept them." },
  { title: "In the kitchen", holds: ["preparing"], empty: "Nothing to cook." },
  { title: "Ready", holds: ["ready"], empty: "Nothing on the counter." },
  {
    title: "With the guest",
    holds: ["served", "on_the_way"],
    empty: "No open bills and no riders out.",
  },
];

/** The kitchen board: every open order of the branch, from the first call to the payment. */
export function OrdersView({
  restaurant,
  branch,
  guard,
  orders,
  fresh,
  onChanged,
}: Shared & {
  orders: Order[] | null;
  fresh: ReadonlySet<number>;
  onChanged: () => Promise<void>;
}) {
  const [openId, setOpenId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const now = useNow();
  const all = orders ?? [];
  const closed = all.filter((order) => !isOpen(order));
  const shown = all.find(({ id }) => id === openId);

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    await guard(async () => {
      await work();
    });
    // Also after a refusal: someone else may have moved the order.
    await onChanged();
    setBusy(false);
  }
  const act: Act = {
    move: (order, status) => run(() => api.moveOrder(order.id, status)),
    pay: (order, payment) =>
      run(() => api.pay(billOf(order, all).map(({ id }) => id), payment)),
    undo: (order) => run(() => api.undoPayment(order.id)),
  };

  return (
    <section aria-label="Orders" aria-busy={!orders}>
      <div className={styles.columns}>
        {COLUMNS.map(({ title, holds, empty }) => {
          const here = all.filter((order) => holds.includes(order.status));
          return (
            <section key={title} className={styles.column} data-new={title === "New"}>
              <h2>
                {title} <span>{here.length || ""}</span>
              </h2>
              {orders && here.length === 0 && <p className="nothing">{empty}</p>}
              {here.map((order) => (
                <Ticket
                  key={order.id}
                  order={order}
                  bill={billOf(order, all)}
                  now={now}
                  fresh={fresh.has(order.id)}
                  busy={busy}
                  act={act}
                  onOpen={() => setOpenId(order.id)}
                />
              ))}
            </section>
          );
        })}
      </div>

      {closed.length > 0 && (
        <details className={styles.closed}>
          <summary>Closed today ({closed.length})</summary>
          <div className="scroll">
            <table>
              <tbody>
                {closed.map((order) => (
                  <tr key={order.id}>
                    <td>
                      <button className="link" onClick={() => setOpenId(order.id)}>
                        {spaced(order.code)}
                      </button>
                    </td>
                    <td>{KIND[order.kind]}</td>
                    <td>{who(order)}</td>
                    <td>{order.status === "cancelled" ? "Cancelled" : `Paid by ${order.payment}`}</td>
                    <td className="number">{money(order.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      {shown && (
        <OrderDialog
          key={shown.id}
          restaurant={restaurant}
          branch={branch}
          order={shown}
          bill={billOf(shown, all)}
          busy={busy}
          act={act}
          onClose={() => setOpenId(null)}
        />
      )}
    </section>
  );
}

export type Act = {
  move: (order: Order, status: Status) => Promise<void>;
  pay: (order: Order, payment: Payment) => Promise<void>;
  undo: (order: Order) => Promise<void>;
};

export const spaced = (code: string) => `${code.slice(0, 3)} ${code.slice(3)}`;

function Ticket({
  order,
  bill,
  now,
  fresh,
  busy,
  act,
  onOpen,
}: {
  order: Order;
  bill: Order[];
  now: number;
  fresh: boolean;
  busy: boolean;
  act: Act;
  onOpen: () => void;
}) {
  const next = nextStep(order);
  const cooking = order.status === "new" || order.status === "preparing";
  const left = minutesLeft(order, now);
  const due = left > 90 ? clock(order.ready_at) : left < 0 ? `${-left} min late` : `${left} min`;

  return (
    <article className={`${styles.ticket}${fresh ? ` ${styles.fresh}` : ""}`}>
      <button className={`${styles.head} ${order.source}`} onClick={onOpen}>
        <b>{who(order) || "Guest"}</b>
        <span>{KIND[order.kind]}</span>
        <small>{spaced(order.code)}</small>
        {cooking && <small className={left < 0 ? styles.late : styles.due}>{due}</small>}
      </button>
      <ul>
        {order.lines.map((line, index) => (
          <li key={index}>
            <b>{line.quantity}</b>
            <span>
              {line.size && `${line.size} `}
              {line.name}
              {line.note && <em>{line.note}</em>}
            </span>
          </li>
        ))}
      </ul>
      {order.notes && <p className={styles.wish}>{order.notes}</p>}
      <footer>
        <span>
          {money(order.total)} <small>{order.paid_at ? `paid, ${order.payment}` : "not paid"}</small>
        </span>
        {waitsForMoney(order) ? (
          <PayButtons order={order} bill={bill} busy={busy} act={act} />
        ) : (
          next && (
            <button
              className="primary"
              disabled={busy}
              onClick={() => act.move(order, next.status)}
            >
              {next.label}
            </button>
          )
        )}
      </footer>
    </article>
  );
}

/** Takes the money. At a table it is always the whole bill, also over several tickets. */
export function PayButtons({
  order,
  bill,
  busy,
  act,
}: {
  order: Order;
  bill: Order[];
  busy: boolean;
  act: Act;
}) {
  const amount = money(sum(bill));
  return (
    <div className={styles.pay}>
      {bill.length > 1 && (
        <small>
          {order.table_name}, {bill.length} tickets: {amount}
        </small>
      )}
      {(["cash", "card"] as const).map((payment) => (
        <button
          key={payment}
          disabled={busy}
          onClick={() => act.pay(order, payment)}
          aria-label={`Take ${amount} by ${payment}`}
        >
          {payment === "cash" ? "Cash" : "Card"}
        </button>
      ))}
    </div>
  );
}
