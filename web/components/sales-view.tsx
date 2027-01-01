import { useEffect, useState } from "react";

import { api, type Sales } from "../lib/api";
import { KIND, type Kind, money } from "../lib/orders";
import { addDays, longDate } from "../lib/time";
import type { Shared } from "./desk";
import styles from "./pos.module.css";

/** The money of one day at one branch, to compare with the drawer in the evening. */
export function SalesView({ restaurant, branch, guard, changed }: Shared & { changed: number }) {
  const [day, setDay] = useState(branch.today);
  const [data, setData] = useState<Sales | null>(null);

  useEffect(() => {
    let current = true;
    void guard(async () => {
      const next = await api.sales(day, branch.id);
      if (current) setData(next);
    });
    return () => {
      current = false;
    };
  }, [guard, day, branch.id, changed]);

  const groups = data?.day === day ? data.groups : [];
  const add = (pick: (group: Sales["groups"][number]) => number, kind?: Kind, payment?: string) =>
    groups
      .filter((group) => (!kind || group.kind === kind) && (!payment || group.payment === payment))
      .reduce((total, group) => total + pick(group), 0);
  const total = add((group) => group.total);
  const count = add((group) => group.orders);
  const most = data?.dishes[0]?.quantity ?? 1;

  return (
    <section aria-label="Sales">
      <div className="day-head">
        <h1>{longDate(day)}</h1>
        <p>Paid orders in {branch.name}, in {restaurant.currency}</p>
        <div className="day-nav">
          <button onClick={() => setDay(addDays(day, -1))} aria-label="Day before">
            ‹
          </button>
          <button onClick={() => setDay(branch.today)} disabled={day === branch.today}>
            Today
          </button>
          <button
            onClick={() => setDay(addDays(day, 1))}
            disabled={day >= branch.today}
            aria-label="Next day"
          >
            ›
          </button>
        </div>
      </div>

      <dl className={styles.stats}>
        <div>
          <dt>Sales</dt>
          <dd>{money(total)}</dd>
        </div>
        <div>
          <dt>Orders</dt>
          <dd>{count}</dd>
        </div>
        <div>
          <dt>Average order</dt>
          <dd>{money(count ? Math.round(total / count / 100) * 100 : 0)}</dd>
        </div>
        <div>
          <dt>Still to be paid</dt>
          <dd>{money(data?.unpaid.total ?? 0)}</dd>
          <small>
            {data?.unpaid.orders ?? 0} open {data?.unpaid.orders === 1 ? "order" : "orders"} now
          </small>
        </div>
      </dl>

      <div className={styles.halves}>
        <section className={styles.card}>
          <h2>How it was paid</h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th />
                  <th className="number">Orders</th>
                  <th className="number">Cash</th>
                  <th className="number">Card</th>
                  <th className="number">Total</th>
                </tr>
              </thead>
              <tbody>
                {(Object.keys(KIND) as Kind[]).map((kind) => (
                  <tr key={kind}>
                    <td>{KIND[kind]}</td>
                    <td className="number">{add((group) => group.orders, kind)}</td>
                    <td className="number">{money(add((group) => group.total, kind, "cash"))}</td>
                    <td className="number">{money(add((group) => group.total, kind, "card"))}</td>
                    <td className="number">{money(add((group) => group.total, kind))}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td>All</td>
                  <td className="number">{count}</td>
                  <td className="number">{money(add((group) => group.total, undefined, "cash"))}</td>
                  <td className="number">{money(add((group) => group.total, undefined, "card"))}</td>
                  <td className="number">{money(total)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="nothing">
            With {money(add((group) => group.service))} service and{" "}
            {money(add((group) => group.delivery))} delivery fees.
          </p>
        </section>
        <section className={styles.card}>
          <h2>Dishes sold most</h2>
          {groups.length === 0 || !data ? (
            <p className="nothing">Nothing was paid on this day.</p>
          ) : (
            <ol className={styles.bars}>
              {data.dishes.map((dish) => (
                <li key={dish.name} title={`${dish.name}: ${money(dish.total)}`}>
                  <span>{dish.name}</span>
                  <i style={{ width: `${(dish.quantity / most) * 100}%` }} />
                  <b>{dish.quantity}</b>
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </section>
  );
}
