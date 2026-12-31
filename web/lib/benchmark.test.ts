import assert from "node:assert/strict";
import { test } from "node:test";

import type { Turn } from "./api.ts";
import {
  byModel, csv, isInUse, median, p95, parts, quantile, ratio, seconds, setups, ticks, total,
} from "./benchmark.ts";

let id = 0;
const turn = (changes: Partial<Turn> = {}): Turn => ({
  id: ++id, source: "benchmark", call_id: null,
  stt_model: "tinyasr", llm_model: "gemini", tts_model: "pocket-tts", at: "2027-01-01T10:00:00Z",
  words_after: 0.5, turn_after: 0.6, answer_after: 1.6, stt_time: null, stt_sound: null,
  word_errors: null, ttft: 0.7, llm_time: 0.8, tokens_in: 2500, tokens_out: 20,
  ttfa: 0.2, tts_time: 1, tts_sound: 1.5,
  ...changes,
});
const near = (value: number | null, wanted: number) =>
  assert.ok(value !== null && Math.abs(value - wanted) < 1e-9, `${value} is not ${wanted}`);

test("quantiles lie between the values", () => {
  assert.equal(quantile([], 0.5), null);
  assert.equal(quantile([3], 0.95), 3);
  assert.equal(quantile([4, 1, 2, 3], 0.5), 2.5);
  near(quantile([0, 10], 0.95), 9.5);
});

test("what was not measured does not count as zero", () => {
  const turns = [turn({ ttft: 1 }), turn({ ttft: null }), turn({ ttft: 3 })];
  assert.equal(median(turns, "ttft"), 2);
  near(p95(turns, "ttft"), 2.9);
  assert.equal(median(turns, "word_errors"), null);
  assert.equal(seconds(null), "–");
  assert.equal(seconds(1.234), "1.23 s");
});

test("the parts of an answer add up to the whole", () => {
  const split = parts(turn())!;
  near(split.rest, 0.1);
  near(total(split), 1.6);
  assert.equal(parts(turn({ ttft: null })), null);
  // Clocks that disagree a little must not give a negative part.
  assert.equal(parts(turn({ answer_after: 1.4 }))!.rest, 0);
});

test("setups are the combinations of models, the fastest first", () => {
  const slow = { stt_model: "whisper-base.en", answer_after: 3 };
  const found = setups([turn(slow), turn(), turn({ answer_after: 2 }), turn(slow)]);
  assert.deepEqual(found.map((one) => [one.stt, one.turns.length]), [
    ["tinyasr", 2],
    ["whisper-base.en", 2],
  ]);
  near(total(found[0]!.parts!), 1.8);
  const inUse = { stt: "tinyasr", llm: "gemini", llm_fallback: null, tts: "pocket-tts" };
  assert.deepEqual(found.map((one) => isInUse(one, inUse)), [true, false]);
});

test("a model collects its answers from every setup", () => {
  const turns = [turn(), turn({ tts_model: "kokoro" }), turn({ llm_model: "" })];
  assert.deepEqual(byModel(turns, "stt_model").map(([name, own]) => [name, own.length]), [
    ["tinyasr", 3],
  ]);
  assert.deepEqual(byModel(turns, "llm_model").map(([name]) => name), ["gemini"]);
  assert.deepEqual(byModel(turns, "tts_model").map(([name]) => name), ["kokoro", "pocket-tts"]);
});

test("speed compares two numbers of the same answer", () => {
  near(ratio([turn(), turn({ tts_time: 2, tts_sound: null })], "tts_sound", "tts_time"), 1.5);
  assert.equal(ratio([turn({ tts_time: 0 })], "tts_sound", "tts_time"), null);
});

test("axis marks are round and cover the highest value", () => {
  assert.deepEqual(ticks(2.1), [0, 0.5, 1, 1.5, 2, 2.5]);
  assert.deepEqual(ticks(0.28), [0, 0.1, 0.2, 0.3]);
  assert.deepEqual(ticks(1), [0, 0.2, 0.4, 0.6, 0.8, 1]);
  assert.equal(ticks(0).length, 2);
});

test("the table for a spreadsheet", () => {
  const [head, row, end] = csv([turn({ llm_model: 'a "b", c', ttft: 0.123456 })]).split("\r\n");
  assert.equal(head!.split(",").length, 19);
  assert.ok(row!.includes('"a ""b"", c"') && row!.includes(",0.1235,"));
  assert.equal(end, "");
});
