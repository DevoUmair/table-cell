export type About = { name: string; address: string; calls: boolean };

export type Table = { name: string; seats: number; area: string };

export type Restaurant = {
  name: string;
  timezone: string;
  today: string;
  slot_minutes: number;
  largest_table: number;
  tables: Table[];
};

export type Booking = {
  id: number;
  code: string;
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

export type InUse = { stt: string; llm: string; llm_fallback: string | null; tts: string };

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
  browserCall: () => request<{ url: string; token: string }>("POST", "/browser-call"),

  // For staff.
  signIn: (password: string) => request<void>("POST", "/session", { password }),
  signOut: () => request<void>("DELETE", "/session"),
  restaurant: () => request<Restaurant>("GET", "/restaurant"),
  day: (day: string) => request<Day>("GET", `/days/${day}`),
  free: (day: string, partySize: number, ignore?: number) =>
    request<string[]>(
      "GET",
      `/days/${day}/free?party_size=${partySize}${ignore ? `&ignore_booking=${ignore}` : ""}`,
    ),
  create: (booking: {
    guest_name: string;
    phone: string | null;
    party_size: number;
    starts_at: string;
    notes: string;
  }) => request<Booking>("POST", "/bookings", booking),
  change: (id: number, change: { party_size: number; starts_at: string }) =>
    request<Booking>("PUT", `/bookings/${id}`, change),
  cancel: (id: number) => request<Booking>("POST", `/bookings/${id}/cancel`),
  calls: () => request<Call[]>("GET", "/calls"),
  benchmark: (days: number | null) =>
    request<Benchmark>("GET", `/benchmark${days ? `?days=${days}` : ""}`),
  messages: () => request<Message[]>("GET", "/messages"),
  messageDone: (id: number) => request<void>("POST", `/messages/${id}/done`),
};
