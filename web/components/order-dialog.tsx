import { useEffect, useRef, useState } from "react";

import type { Branch, Restaurant } from "../lib/api";
import { isOpen, KIND, money, type Order, stepBefore, sum, who } from "../lib/orders";
import { clock, stamp } from "../lib/time";
import { SOURCE } from "./board";
import { type Act, PayButtons, spaced } from "./orders-view";
import styles from "./pos.module.css";

const STATUS: Record<Order["status"], string> = {
  new: "New",
  preparing: "In the kitchen",
  ready: "Ready",
  on_the_way: "On the way",
  served: "Served",
  done: "Closed",
  cancelled: "Cancelled",
};

/** Everything about one order, with the rarer buttons and the receipt. */
export function OrderDialog({
  restaurant,
  branch,
  order,
  bill,
  busy,
  act,
  onClose,
}: {
  restaurant: Restaurant;
  branch: Branch;
  order: Order;
  bill: Order[];
  busy: boolean;
  act: Act;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [cancelling, setCancelling] = useState(false);
  const before = stepBefore(order);
  useEffect(() => dialog.current?.showModal(), []);

  // A table gets one receipt for everything that is still open.
  const printed = order.kind === "table" && !order.paid_at && bill.length ? bill : [order];

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="order-title">
      <div className={styles.details}>
        <h2 id="order-title">
          {order.kind === "table" ? "Table " : ""}
          {who(order) || "Guest"}
          {order.kind !== "table" && `, ${KIND[order.kind].toLowerCase()}`}
        </h2>
        <dl>
          <dt>Code</dt>
          <dd>{spaced(order.code)}</dd>
          <dt>Status</dt>
          <dd>
            {STATUS[order.status]}
            {order.paid_at && `, paid by ${order.payment}`}
          </dd>
          <dt>{order.kind === "delivery" ? "At the door" : "Ready"}</dt>
          <dd>{clock(order.ready_at)}</dd>
          {order.kind === "table" && order.guest_name && (
            <>
              <dt>Name</dt>
              <dd>{order.guest_name}</dd>
            </>
          )}
          {order.phone && (
            <>
              <dt>Phone</dt>
              <dd>
                <a href={`tel:${order.phone}`}>{order.phone}</a>
              </dd>
            </>
          )}
          {order.address && (
            <>
              <dt>Address</dt>
              <dd>{order.address}</dd>
            </>
          )}
          <dt>Taken by</dt>
          <dd>
            {SOURCE[order.source]}, {clock(order.created_at)}
          </dd>
          {order.notes && (
            <>
              <dt>Note</dt>
              <dd>{order.notes}</dd>
            </>
          )}
        </dl>

        <div className={styles.receipt}>
          <h3>{restaurant.name}</h3>
          <p>
            {branch.name}, {stamp(order.created_at, restaurant.timezone)}
          </p>
          <p>
            {KIND[order.kind]} {who(order)}, {printed.map(({ code }) => spaced(code)).join(", ")}
          </p>
          <table>
            <tbody>
              {printed.flatMap(({ id, lines }) =>
                lines.map((line, index) => (
                  <tr key={`${id}-${index}`}>
                    <td>{line.quantity}</td>
                    <td>
                      {line.size && `${line.size} `}
                      {line.name}
                      {line.note && <small>{line.note}</small>}
                    </td>
                    <td className="number">{money(line.quantity * line.unit_price)}</td>
                  </tr>
                )),
              )}
              <Extra label="Delivery" cents={printed.reduce((all, one) => all + one.delivery_fee, 0)} />
              <Extra label="Service" cents={printed.reduce((all, one) => all + one.service_charge, 0)} />
              <tr className={styles.total}>
                <td />
                <td>Total {restaurant.currency}</td>
                <td className="number">{money(sum(printed))}</td>
              </tr>
            </tbody>
          </table>
          <p>{order.paid_at ? `Paid by ${order.payment}. Thank you!` : "Not paid yet"}</p>
        </div>

        <div className="actions">
          <button className="quiet" onClick={() => dialog.current?.close()}>
            Close
          </button>
          <button onClick={() => window.print()}>Print</button>
          {before && (
            <button disabled={busy} onClick={() => act.move(order, before)}>
              Back to “{STATUS[before].toLowerCase()}”
            </button>
          )}
          {order.paid_at && (
            <button disabled={busy} onClick={() => act.undo(order)}>
              Undo payment
            </button>
          )}
          {isOpen(order) && !order.paid_at && (
            <>
              {cancelling ? (
                <button
                  className="danger"
                  disabled={busy}
                  onClick={async () => {
                    await act.move(order, "cancelled");
                    dialog.current?.close();
                  }}
                >
                  Yes, cancel it
                </button>
              ) : (
                <button onClick={() => setCancelling(true)}>Cancel order</button>
              )}
              <PayButtons order={order} bill={bill} busy={busy} act={act} />
            </>
          )}
        </div>
      </div>
    </dialog>
  );
}

function Extra({ label, cents }: { label: string; cents: number }) {
  if (!cents) return null;
  return (
    <tr>
      <td />
      <td>{label}</td>
      <td className="number">{money(cents)}</td>
    </tr>
  );
}
