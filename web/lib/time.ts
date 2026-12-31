// The server sends booking times with the restaurant's own offset, such as
// "2027-01-02T19:30:00+05:30". Reading the text keeps restaurant time on every computer.

export const clock = (iso: string) => iso.slice(11, 16);

export function addDays(day: string, days: number): string {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

export const longDate = (day: string) =>
  new Intl.DateTimeFormat("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    timeZone: "UTC",
  }).format(new Date(`${day}T00:00:00Z`));

/** A moment in the restaurant's time zone, such as "1 Jan, 19:30". */
export const stamp = (iso: string, timeZone: string) =>
  new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(iso));

/** Where a booking sits on the board, as parts of the opening time from 0 to 1. */
export function place(opens: string, closes: string, starts: string, ends: string) {
  const [open, close, start, end] = [opens, closes, starts, ends].map((iso) => Date.parse(iso)) as [
    number,
    number,
    number,
    number,
  ];
  const at = (moment: number) => Math.min(1, Math.max(0, (moment - open) / (close - open)));
  return { left: at(start), width: at(end) - at(start) };
}

/** The full hours inside the opening time, with their place on the board. */
export function hourMarks(opens: string, closes: string): { label: string; at: number }[] {
  const [open, close] = [Date.parse(opens), Date.parse(closes)];
  const [hour, minute] = clock(opens).split(":").map(Number) as [number, number];
  const marks = [];
  let moment = open + ((60 - minute) % 60) * 60_000;
  let label = minute ? hour + 1 : hour;
  for (; moment < close; moment += 3_600_000, label += 1) {
    marks.push({
      label: `${String(label % 24).padStart(2, "0")}:00`,
      at: (moment - open) / (close - open),
    });
  }
  return marks;
}

export function duration(startedAt: string, endedAt: string): string {
  const seconds = Math.max(0, Math.round((Date.parse(endedAt) - Date.parse(startedAt)) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
