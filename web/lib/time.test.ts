import assert from "node:assert/strict";
import { test } from "node:test";

import { addDays, clock, duration, hourMarks, longDate, place } from "./time.ts";

const opens = "2027-01-02T12:00:00+05:30";
const closes = "2027-01-02T22:00:00+05:30";

test("clock shows restaurant time on any computer", () => {
  assert.equal(clock("2027-01-02T19:30:00+05:30"), "19:30");
});

test("days move across months and years", () => {
  assert.equal(addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(addDays("2027-03-01", -1), "2027-02-28");
  assert.equal(longDate("2027-01-02"), "Saturday 2 January");
});

test("a booking is placed by its time", () => {
  const spot = place(opens, closes, "2027-01-02T17:00:00+05:30", "2027-01-02T18:00:00+05:30");
  assert.ok(Math.abs(spot.left - 0.5) < 1e-9 && Math.abs(spot.width - 0.1) < 1e-9);
});

test("a booking past closing time stays on the board", () => {
  const spot = place(opens, closes, "2027-01-02T21:00:00+05:30", "2027-01-02T23:00:00+05:30");
  assert.ok(Math.abs(spot.left + spot.width - 1) < 1e-9);
});

test("hour marks start at the first full hour and pass midnight", () => {
  const marks = hourMarks("2027-01-02T18:30:00+05:30", "2027-01-03T01:00:00+05:30");
  assert.deepEqual(
    marks.map((mark) => mark.label),
    ["19:00", "20:00", "21:00", "22:00", "23:00", "00:00"],
  );
});

test("call length", () => {
  assert.equal(duration("2027-01-02T10:00:00Z", "2027-01-02T10:02:05Z"), "2:05");
});
