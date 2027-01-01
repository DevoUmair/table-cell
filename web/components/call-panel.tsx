"use client";

import { useEffect, useRef, useState } from "react";

import { api, type About, type Menu } from "../lib/api";
import { money } from "../lib/orders";
import type { Show, Ticket } from "../lib/use-call";
import styles from "./call-page.module.css";

/** What the agent shows next to the talk. A tap does the same as saying it. */
export function CallPanel({
  ticket,
  show,
  branch,
  about,
  say,
}: {
  ticket: Ticket | null;
  show: Show | null;
  branch: string | null;
  about: About | null;
  say: (words: string) => void;
}) {
  const [tab, setTab] = useState<"menu" | "ticket">("menu");
  const saved = ticket?.state === "confirmed";
  // What is new comes to the front: the menu that was asked for, or the order that was saved.
  useEffect(() => setTab("menu"), [show]);
  useEffect(() => {
    if (saved) setTab("ticket");
  }, [saved]);

  if (show?.view === "branches") return <Branches about={about} say={say} />;
  const filled = ticket && (ticket.lines?.length || ticket.rows.length) ? ticket : null;
  if (show?.view !== "menu") return filled && <TicketCard ticket={filled} />;
  const portions = filled?.lines?.reduce((sum, line) => sum + line.quantity, 0);
  return (
    <div className={styles.panel} data-view="menu">
      {filled && (
        <div className={styles.tabs} role="group" aria-label="What to show">
          <button aria-pressed={tab === "menu"} onClick={() => setTab("menu")}>
            Menu
          </button>
          <button aria-pressed={tab === "ticket"} onClick={() => setTab("ticket")}>
            {filled.kind === "order" ? "Your order" : "Your table"}
            {!!portions && <b>{portions}</b>}
          </button>
        </div>
      )}
      {filled && tab === "ticket" ? (
        <TicketCard ticket={filled} />
      ) : (
        <MenuCard show={show} branch={branch} say={say} />
      )}
    </div>
  );
}

function Branches({ about, say }: { about: About | null; say: (words: string) => void }) {
  return (
    <section className={styles.panel} data-view="branches" aria-labelledby="branches-title">
      <h2 id="branches-title">Which branch?</h2>
      <p>Say its name, or tap it.</p>
      {about?.branches.map(({ id, name, address, today }) => (
        <button key={id} className={styles.branch} onClick={() => say(`${name}, please.`)}>
          <strong>{name}</strong>
          <span>{address}</span>
          <small>{today}</small>
        </button>
      ))}
    </section>
  );
}

function MenuCard({
  show,
  branch,
  say,
}: {
  show: Extract<Show, { view: "menu" }>;
  branch: string | null;
  say: (words: string) => void;
}) {
  const { menu, problem } = useMenu(true);
  const card = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Only this card scrolls, never the page.
    const box = card.current;
    const part = [...(box?.querySelectorAll("section") ?? [])].find(
      (section) => section.dataset.name === show.category,
    );
    if (box) box.scrollTop = part ? part.offsetTop : 0;
  }, [show, menu]);

  return (
    <div className={styles.paper} ref={card} tabIndex={0} role="region" aria-label="Menu">
      <header>
        <h2>{branch ? `Menu in ${branch}` : "Menu"}</h2>
        {menu && <span>Prices in {menu.currency}</span>}
      </header>
      {problem && <p role="alert">{problem}</p>}
      {menu && <Dishes menu={menu} only={show.only} soldOut={show.sold_out} say={say} />}
    </div>
  );
}

/** The menu by category. With `say`, a tap on a price orders the dish. */
function Dishes({
  menu,
  only = null,
  soldOut = [],
  say,
}: {
  menu: Menu;
  only?: string[] | null;
  soldOut?: string[];
  say?: (words: string) => void;
}) {
  return menu.categories.map(({ name, items }) => {
    const shown = items.filter((item) => !only || only.includes(item.id));
    if (!shown.length) return null;
    return (
      <section key={name} className={styles.dishes} data-name={name}>
        <h3>{name}</h3>
        <ul>
          {shown.map((item) => {
            const gone = soldOut.includes(item.id);
            const prices: [string, number][] =
              item.price !== null ? [["", item.price]] : Object.entries(item.sizes);
            return (
              <li key={item.id} data-gone={gone}>
                <span>
                  {item.name}
                  <small>{[item.about, ...item.tags].filter(Boolean).join(", ")}</small>
                </span>
                <span>
                  {gone
                    ? "Sold out today"
                    : prices.map(([size, price]) => {
                        const dish = [size, item.name].filter(Boolean).join(" ");
                        const label = (
                          <>
                            {size && <small>{size}</small>} {money(price)}
                          </>
                        );
                        return say ? (
                          <button
                            key={size}
                            onClick={() => say(`One ${dish}, please.`)}
                            aria-label={`Order ${dish}, ${money(price)}`}
                          >
                            {label}
                          </button>
                        ) : (
                          <span key={size}>{label}</span>
                        );
                      })}
                </span>
              </li>
            );
          })}
        </ul>
      </section>
    );
  });
}

/** What was understood so far. A wrong name or dish is seen here before it is saved. */
function TicketCard({ ticket }: { ticket: Ticket }) {
  const title = ticket.kind === "order" ? "Your order" : "Your table";
  const state = { open: "Not saved yet", confirmed: "Saved", cancelled: "Cancelled" };
  return (
    <aside className={styles.ticket} data-state={ticket.state} aria-label={title}>
      <header>
        <h2>{title}</h2>
        <span>{state[ticket.state]}</span>
      </header>
      {ticket.code && (
        <p className={styles.code}>
          <small>Code</small> {ticket.code.slice(0, 3)} {ticket.code.slice(3)}
        </p>
      )}
      {!!ticket.lines?.length && (
        <ul>
          {ticket.lines.map((line, index) => (
            <li key={index}>
              <b>{line.quantity}</b>
              <span>
                {line.text}
                {line.note && <small>{line.note}</small>}
              </span>
              <span>{money(line.cost)}</span>
            </li>
          ))}
          <li className={styles.total}>
            <span>Total {ticket.currency}</span>
            <span>{money(ticket.total ?? 0)}</span>
          </li>
        </ul>
      )}
      <dl>
        {ticket.rows.map(([label, text]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{text}</dd>
          </div>
        ))}
      </dl>
    </aside>
  );
}

/** Opens the menu on the start page, without a call. */
export function MenuButton() {
  const dialog = useRef<HTMLDialogElement>(null);
  const [asked, setAsked] = useState(0);
  const { menu, problem } = useMenu(asked > 0, asked);

  return (
    <>
      <button
        className={styles.menuButton}
        onClick={() => {
          dialog.current?.showModal();
          setAsked((times) => times + 1);
        }}
      >
        See the menu
      </button>
      <dialog
        ref={dialog}
        className={styles.menu}
        aria-labelledby="menu-title"
        onClick={({ target }) => target === dialog.current && dialog.current.close()}
      >
        <header>
          <h2 id="menu-title">Menu</h2>
          <button onClick={() => dialog.current?.close()}>Close</button>
        </header>
        {problem && <p role="alert">{problem}</p>}
        {menu && <Dishes menu={menu} />}
        {menu && <p>Prices in {menu.currency}</p>}
      </dialog>
    </>
  );
}

/** Loads the menu once it is needed. Another value of `attempt` tries again after a failure. */
function useMenu(needed: boolean, attempt = 0) {
  const [menu, setMenu] = useState<Menu | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (!needed || menu) return;
    setProblem("");
    api.menu().then(setMenu, (error: Error) => setProblem(error.message));
  }, [needed, attempt, menu]);
  return { menu, problem };
}
