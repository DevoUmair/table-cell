// The steps of an order and the sums of the register. The server checks all of it again.

export type Kind = "pickup" | "delivery" | "table";
export type Status =
  | "new"
  | "preparing"
  | "ready"
  | "on_the_way"
  | "served"
  | "done"
  | "cancelled";
export type Payment = "cash" | "card";

export type OrderLine = {
  item_id: string;
  name: string;
  size: string;
  quantity: number;
  unit_price: number;
  note: string;
};

export type Order = {
  id: number;
  code: string;
  branch: string;
  kind: Kind;
  status: Status;
  table_name: string | null;
  guest_name: string;
  phone: string | null;
  address: string;
  notes: string;
  subtotal: number;
  delivery_fee: number;
  service_charge: number;
  total: number;
  ready_at: string;
  payment: Payment | null;
  paid_at: string | null;
  source: "phone" | "browser" | "staff";
  created_at: string;
  lines: OrderLine[];
};

export const KIND: Record<Kind, string> = {
  pickup: "Pickup",
  delivery: "Delivery",
  table: "Table",
};

const STEPS: Record<Kind, Status[]> = {
  pickup: ["new", "preparing", "ready", "done"],
  delivery: ["new", "preparing", "ready", "on_the_way", "done"],
  table: ["new", "preparing", "ready", "served", "done"],
};

/** What the button on a ticket does next, and what it says. */
const BUTTON: Partial<Record<Status, string>> = {
  preparing: "Accept",
  ready: "Ready",
  on_the_way: "Send out",
  served: "Served",
};
const LAST: Record<Kind, string> = { pickup: "Collected", delivery: "Delivered", table: "Close" };

export const isOpen = (order: Order) => order.status !== "done" && order.status !== "cancelled";

export function nextStep(order: Order): { status: Status; label: string } | null {
  const steps = STEPS[order.kind];
  const status = steps[steps.indexOf(order.status) + 1];
  if (!isOpen(order) || !status) return null;
  return { status, label: BUTTON[status] ?? LAST[order.kind] };
}

export function stepBefore(order: Order): Status | null {
  const steps = STEPS[order.kind];
  const at = steps.indexOf(order.status);
  return isOpen(order) && at > 0 ? (steps[at - 1] ?? null) : null;
}

/** An order that only waits for the money: paying it also closes it. */
export const waitsForMoney = (order: Order) =>
  isOpen(order) && !order.paid_at && nextStep(order)?.status === "done";

/** Everything that a table still has to pay, or only this order if it is not at a table. */
export function billOf(order: Order, all: Order[]): Order[] {
  if (order.kind !== "table") return [order];
  return all.filter(
    (other) =>
      other.kind === "table" &&
      other.table_name === order.table_name &&
      isOpen(other) &&
      !other.paid_at,
  );
}

export const sum = (orders: Order[]) => orders.reduce((total, order) => total + order.total, 0);

export const who = (order: Order) =>
  order.kind === "table" ? (order.table_name ?? "") : order.guest_name;

/** Minutes until an order should be ready. Less than 0 means that it is late. */
export const minutesLeft = (order: Order, now: number) =>
  Math.round((Date.parse(order.ready_at) - now) / 60_000);

/** 145000 is "1,450". Cents are shown only if there are any. */
export const money = (cents: number) =>
  (cents / 100).toLocaleString("en-US", {
    minimumFractionDigits: cents % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  });

export type CartLine = Omit<OrderLine, "name"> & { name: string; key: string };

export function addToCart(cart: CartLine[], dish: Omit<CartLine, "key" | "quantity">): CartLine[] {
  const key = `${dish.item_id}|${dish.size}|${dish.note}`;
  const there = cart.find((line) => line.key === key);
  if (!there) return [...cart, { ...dish, key, quantity: 1 }];
  return cart.map((line) => (line === there ? { ...line, quantity: line.quantity + 1 } : line));
}

export type Prices = { service_percent: number; delivery_fee: number; free_delivery_from: number };

export function totals(cart: CartLine[], kind: Kind, prices: Prices) {
  const subtotal = cart.reduce((total, line) => total + line.quantity * line.unit_price, 0);
  const free = prices.free_delivery_from > 0 && subtotal >= prices.free_delivery_from;
  const delivery = kind === "delivery" && !free ? prices.delivery_fee : 0;
  const service = kind === "table" ? Math.round((subtotal * prices.service_percent) / 100) : 0;
  return { subtotal, delivery, service, total: subtotal + delivery + service };
}
