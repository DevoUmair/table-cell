import { type FormEvent, useEffect, useState } from "react";

import { api, type CustomerRow, type Item, type Menu } from "../lib/api";
import {
  addToCart,
  type CartLine,
  isOpen,
  type Kind,
  KIND,
  money,
  type Order,
  sum,
  totals,
} from "../lib/orders";
import type { Shared } from "./desk";
import styles from "./pos.module.css";

/** The register: tap the dishes, choose who gets them, and send the ticket to the kitchen. */
export function RegisterView({
  restaurant,
  branch,
  guard,
  menu,
  orders,
  changed,
  onPlaced,
}: Shared & {
  menu: Menu | null;
  orders: Order[] | null;
  changed: number;
  onPlaced: (order: Order) => void;
}) {
  const [cart, setCart] = useState<CartLine[]>([]);
  const [kind, setKind] = useState<Kind>("table");
  const [table, setTable] = useState("");
  const [guest, setGuest] = useState({ name: "", phone: "", address: "", notes: "" });
  const [known, setKnown] = useState<CustomerRow | null>(null);
  const [gone, setGone] = useState<ReadonlySet<string>>(new Set());
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(
    () => void guard(async () => setGone(new Set(await api.soldOut(branch.id)))),
    [guard, branch.id, changed],
  );

  // A guest who has been here before does not spell the name and the address again.
  const digits = guest.phone.replace(/\D/g, "");
  useEffect(() => {
    setKnown(null);
    if (digits.length < 9) return;
    let current = true;
    const timer = setTimeout(() => {
      void api.customers(guest.phone).then(([found]) => {
        if (!current || !found) return;
        setKnown(found);
        setGuest((before) => ({
          ...before,
          name: before.name || found.name,
          address: before.address || found.address,
        }));
      }, () => {});
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [digits, guest.phone]);

  const bill = totals(cart, kind, restaurant);
  const openAt = (name: string) =>
    sum((orders ?? []).filter((o) => o.table_name === name && isOpen(o) && !o.paid_at));
  const words = search.trim().toLowerCase();
  const categories = (menu?.categories ?? [])
    .map(({ name, items }) => ({
      name,
      items: items.filter((item) => item.name.toLowerCase().includes(words)),
    }))
    .filter(({ items }) => items.length > 0);

  function add(item: Item, size: string, price: number) {
    setCart(addToCart(cart, { item_id: item.id, name: item.name, size, unit_price: price, note: "" }));
  }
  const change = (key: string, changes: Partial<CartLine>) =>
    setCart(
      cart
        .map((line) => (line.key === key ? { ...line, ...changes } : line))
        .filter((line) => line.quantity > 0),
    );

  async function send(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    await guard(async () => {
      const order = await api.placeOrder({
        branch: branch.id,
        kind,
        lines: cart.map(({ item_id, size, quantity, note }) => ({ item_id, size, quantity, note })),
        table_name: kind === "table" ? table : null,
        guest_name: guest.name,
        phone: guest.phone.trim() || null,
        address: kind === "delivery" ? guest.address : "",
        notes: guest.notes,
      });
      setCart([]);
      setTable("");
      setGuest({ name: "", phone: "", address: "", notes: "" });
      onPlaced(order);
    });
    setBusy(false);
  }

  const field = (name: keyof typeof guest) => ({
    value: guest[name],
    autoComplete: "off",
    onChange: ({ target }: { target: HTMLInputElement }) =>
      setGuest({ ...guest, [name]: target.value }),
  });

  return (
    <section className={styles.register} aria-label="New order">
      <div className={styles.dishes}>
        <input
          type="search"
          placeholder="Search the menu"
          aria-label="Search the menu"
          value={search}
          onChange={({ target }) => setSearch(target.value)}
        />
        {menu && categories.length === 0 && <p className="nothing">No dish has that name.</p>}
        {categories.map(({ name, items }) => (
          <section key={name}>
            <h2>{name}</h2>
            <div className={styles.tiles}>
              {items.map((item) => {
                const out = gone.has(item.id);
                const sizes = Object.entries(item.sizes);
                return (
                  <div key={item.id} className={styles.tile} data-out={out}>
                    <b>{item.name}</b>
                    {out ? (
                      <small>Sold out</small>
                    ) : (
                      <span>
                        {(sizes.length ? sizes : [["", item.price ?? 0] as const]).map(
                          ([size, price]) => (
                            <button
                              key={size}
                              onClick={() => add(item, size, price)}
                              aria-label={`Add ${size} ${item.name}`}
                            >
                              {size && <small>{size}</small>}
                              {money(price)}
                            </button>
                          ),
                        )}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </div>

      <form className={styles.cart} onSubmit={send}>
        <div className={styles.kinds} role="group" aria-label="Kind of order">
          {(Object.keys(KIND) as Kind[])
            .filter((name) => name !== "delivery" || branch.delivers)
            .map((name) => (
              <button
                key={name}
                type="button"
                aria-pressed={kind === name}
                onClick={() => setKind(name)}
              >
                {KIND[name]}
              </button>
            ))}
        </div>

        {cart.length === 0 ? (
          <p className="nothing">Tap a price to add a dish.</p>
        ) : (
          <ul className={styles.lines}>
            {cart.map((line) => (
              <li key={line.key}>
                <span>
                  {line.size && `${line.size} `}
                  {line.name}
                </span>
                <span className={styles.count}>
                  <button
                    type="button"
                    aria-label={`One ${line.name} less`}
                    onClick={() => change(line.key, { quantity: line.quantity - 1 })}
                  >
                    −
                  </button>
                  <b>{line.quantity}</b>
                  <button
                    type="button"
                    aria-label={`One more ${line.name}`}
                    onClick={() => change(line.key, { quantity: line.quantity + 1 })}
                  >
                    +
                  </button>
                </span>
                <span className="number">{money(line.quantity * line.unit_price)}</span>
                <input
                  placeholder="Wish, such as less spicy"
                  aria-label={`Wish for ${line.name}`}
                  maxLength={120}
                  value={line.note}
                  onChange={({ target }) => change(line.key, { note: target.value })}
                />
              </li>
            ))}
          </ul>
        )}

        {kind === "table" ? (
          <label>
            Table
            <select required value={table} onChange={({ target }) => setTable(target.value)}>
              <option value="">Choose</option>
              {branch.tables.map(({ name, seats, area }) => (
                <option key={name} value={name}>
                  {name}, {seats} seats, {area}
                  {openAt(name) ? `, open bill ${money(openAt(name))}` : ""}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <>
            <div className={styles.pair}>
              <label>
                Phone
                <input type="tel" maxLength={30} {...field("phone")} />
              </label>
              <label>
                Name
                <input required maxLength={80} {...field("name")} />
              </label>
            </div>
            {known && (
              <p className={styles.known}>
                Known guest: {known.orders} {known.orders === 1 ? "order" : "orders"},{" "}
                {known.bookings} {known.bookings === 1 ? "booking" : "bookings"}
                {known.notes && <b>{known.notes}</b>}
              </p>
            )}
            {kind === "delivery" && (
              <label>
                Address
                <input required maxLength={200} {...field("address")} />
              </label>
            )}
          </>
        )}
        <label>
          Note for the kitchen (optional)
          <input maxLength={300} {...field("notes")} />
        </label>

        <dl className={styles.sums}>
          {bill.delivery > 0 && (
            <>
              <dt>Delivery</dt>
              <dd>{money(bill.delivery)}</dd>
            </>
          )}
          {bill.service > 0 && (
            <>
              <dt>Service {restaurant.service_percent}%</dt>
              <dd>{money(bill.service)}</dd>
            </>
          )}
          <dt className={styles.total}>Total {restaurant.currency}</dt>
          <dd className={styles.total}>{money(bill.total)}</dd>
        </dl>
        <button className="primary" disabled={busy || cart.length === 0}>
          Send to the kitchen
        </button>
      </form>
    </section>
  );
}
