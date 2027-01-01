import type { Kind, Order, Payment, Status } from "./orders";

export type About = {
  name: string;
  branches: { id: string; name: string; address: string; today: string }[];
  calls: boolean;
};

export type Item = {
  id: string;
  name: string;
  price: number | null;
  sizes: Record<string, number>;
  about: string;
  tags: string[];
};

export type Menu = { currency: string; categories: { name: string; items: Item[] }[] };

export type Table = { name: string; seats: number; area: string };

export type Branch = {
  id: string;
  name: string;
  today: string;
  largest_table: number;
  delivers: boolean;
  tables: Table[];
};

export type Restaurant = {
  name: string;
  timezone: string;
  currency: string;
  slot_minutes: number;
  service_percent: number;
  delivery_fee: number;
  free_delivery_from: number;
  branches: Branch[];
};

export type Booking = {
  id: number;
  code: string;
  branch: string;
  table_name: string;
  guest_name: string;
  phone: string | null;
  party_size: number;
  starts_at: string;
  ends_at: string;
  status: "confirmed" | "cancelled";
  notes: string;
  source: "phone" | "browser" | "staff";
};

export type Day = {
  day: string;
  opens: string | null;
  closes: string | null;
  bookings: Booking[];
};

export type Call = {
  id: string;
  caller_phone: string | null;
  channel: "phone" | "browser";
  started_at: string;
  ended_at: string | null;
  outcome: string;
  median_delay: number | null;
  stt_model: string | null;
  llm_models: string[] | null;
  tts_model: string | null;
};

export type Message = {
  id: number;
  guest_name: string;
  phone: string | null;
  body: string;
  created_at: string;
  done_at: string | null;
};

export type Customer = {
  id: number;
  phone: string;
  name: string;
  address: string;
  notes: string;
  last_seen: string;
};
export type CustomerRow = Customer & { bookings: number; orders: number; spent: number };
export type CustomerHistory = Customer & { bookings: Booking[]; orders: Order[] };

export type Sales = {
  day: string;
  groups: {
    kind: Kind;
    payment: Payment;
    orders: number;
    total: number;
    delivery: number;
    service: number;
  }[];
  dishes: { name: string; quantity: number; total: number }[];
  unpaid: { orders: number; total: number };
};

export type NewOrder = {
  branch: string;
  kind: Kind;
  lines: { item_id: string; size: string; quantity: number; note: string }[];
  table_name: string | null;
  guest_name: string;
  phone: string | null;
  address: string;
  notes: string;
};

/** One answer of the agent. Times are in seconds, and null means that it was not measured. */
export type Turn = {
  id: number;
  source: "call" | "benchmark";
  call_id: string | null;
  stt_model: string;
  llm_model: string;
  tts_model: string;
  at: string;
  words_after: number | null;
  turn_after: number | null;
  answer_after: number | null;
  stt_time: number | null;
  stt_sound: number | null;
  word_errors: number | null;
  ttft: number | null;
  llm_time: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  ttfa: number | null;
  tts_time: number | null;
  tts_sound: number | null;
};

export type InUse = { stt: string; llm: string; llm_next: string[]; tts: string };

export type Benchmark = { in_use: InUse; timezone: string; turns: Turn[] };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check the connection and try again.");
  }
  if (!response.ok) {
    const answer = await response.json().catch(() => null);
    const detail = typeof answer?.detail === "string" ? answer.detail : null;
    throw new ApiError(response.status, detail ?? "Something went wrong. Please try again.");
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export const api = {
  // For guests, without a password.
  about: () => request<About>("GET", "/about"),
  menu: () => request<Menu>("GET", "/menu"),
  browserCall: () => request<{ url: string; token: string }>("POST", "/browser-call"),

  // For staff.
  signIn: (password: string) => request<void>("POST", "/session", { password }),
  signOut: () => request<void>("DELETE", "/session"),
  restaurant: () => request<Restaurant>("GET", "/restaurant"),
  day: (day: string, branch: string) => request<Day>("GET", `/days/${day}?branch=${branch}`),
  free: (day: string, partySize: number, branch: string, ignore?: number) =>
    request<string[]>(
      "GET",
      `/days/${day}/free?party_size=${partySize}&branch=${branch}` +
        (ignore ? `&ignore_booking=${ignore}` : ""),
    ),
  create: (booking: {
    branch: string;
    guest_name: string;
    phone: string | null;
    party_size: number;
    starts_at: string;
    notes: string;
  }) => request<Booking>("POST", "/bookings", booking),
  change: (id: number, change: { party_size: number; starts_at: string }) =>
    request<Booking>("PUT", `/bookings/${id}`, change),
  cancel: (id: number) => request<Booking>("POST", `/bookings/${id}/cancel`),
  orders: (branch: string) => request<Order[]>("GET", `/orders?branch=${branch}`),
  placeOrder: (order: NewOrder) => request<Order>("POST", "/orders", order),
  moveOrder: (id: number, status: Status) =>
    request<Order>("PUT", `/orders/${id}/status`, { status }),
  pay: (orders: number[], payment: Payment) =>
    request<Order[]>("POST", "/orders/pay", { order_ids: orders, payment }),
  undoPayment: (id: number) => request<Order>("POST", `/orders/${id}/undo-payment`),
  soldOut: (branch: string) => request<string[]>("GET", `/sold-out?branch=${branch}`),
  setSoldOut: (branch: string, item: string, soldOut: boolean) =>
    request<void>("PUT", "/sold-out", { branch, item_id: item, sold_out: soldOut }),
  sales: (day: string, branch: string) => request<Sales>("GET", `/sales/${day}?branch=${branch}`),
  customers: (search: string) =>
    request<CustomerRow[]>("GET", `/customers?search=${encodeURIComponent(search)}`),
  customer: (id: number) => request<CustomerHistory>("GET", `/customers/${id}`),
  changeCustomer: (id: number, change: { name: string; address: string; notes: string }) =>
    request<Customer>("PUT", `/customers/${id}`, change),
  calls: () => request<Call[]>("GET", "/calls"),
  benchmark: (days: number | null) =>
    request<Benchmark>("GET", `/benchmark${days ? `?days=${days}` : ""}`),
  messages: () => request<Message[]>("GET", "/messages"),
  messageDone: (id: number) => request<void>("POST", `/messages/${id}/done`),
};
