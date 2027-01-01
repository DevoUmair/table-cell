import { useCallback, useEffect, useState } from "react";

import { api, type Menu } from "../lib/api";
import { money } from "../lib/orders";
import type { Shared } from "./desk";
import styles from "./pos.module.css";

/** Every dish with its price, and a switch for what the branch cannot serve now. */
export function MenuView({
  branch,
  guard,
  menu,
  changed,
}: Shared & { menu: Menu | null; changed: number }) {
  const [gone, setGone] = useState<ReadonlySet<string> | null>(null);
  const load = useCallback(
    () => guard(async () => setGone(new Set(await api.soldOut(branch.id)))),
    [guard, branch.id],
  );
  useEffect(() => void load(), [load, changed]);

  return (
    <section aria-label="Menu" aria-busy={!menu || !gone}>
      <div className="day-head">
        <h1>Menu in {branch.name}</h1>
        <p>A dish that is switched off cannot be ordered, on the phone or here.</p>
      </div>
      <div className={styles.menu}>
        {menu?.categories.map(({ name, items }) => (
          <section key={name} className={styles.card}>
            <h2>{name}</h2>
            <ul>
              {items.map((item) => {
                const out = gone?.has(item.id) ?? false;
                const sizes = Object.entries(item.sizes);
                return (
                  <li key={item.id} data-out={out}>
                    <span>
                      <b>{item.name}</b>
                      <small>{[item.about, ...item.tags].filter(Boolean).join(", ")}</small>
                    </span>
                    <span className="number">
                      {sizes.length
                        ? sizes.map(([, price]) => money(price)).join(" / ")
                        : money(item.price ?? 0)}
                    </span>
                    <button
                      role="switch"
                      aria-checked={!out}
                      aria-label={`${item.name} available`}
                      disabled={!gone}
                      onClick={() => guard(async () => {
                        await api.setSoldOut(branch.id, item.id, !out);
                        await load();
                      })}
                    >
                      {out ? "Sold out" : "Available"}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </section>
  );
}
