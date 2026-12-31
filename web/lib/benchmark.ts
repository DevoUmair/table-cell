import type { InUse, Turn } from "./api";

/** The fields of a turn that hold a number. */
export type Measure = {
  [Key in keyof Turn]: Turn[Key] extends number | null ? Key : never;
}[Exclude<keyof Turn, "id">];

/** The parts that follow each other from the guest's last word to the agent's first sound. */
export type Parts = { hearing: number; thinking: number; rest: number; speaking: number };

export type Setup = {
  key: string;
  stt: string;
  llm: string;
  tts: string;
  turns: Turn[];
  /** The average of each part, because averages add up and medians do not. */
  parts: Parts | null;
};

/** The value below which a share of all values lies, such as 0.5 for the median. */
export function quantile(values: number[], share: number): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const position = (sorted.length - 1) * share;
  const below = Math.floor(position);
  const [low, high] = [sorted[below]!, sorted[Math.min(below + 1, sorted.length - 1)]!];
  return low + (high - low) * (position - below);
}

export const average = (values: number[]): number | null =>
  values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;

export const measured = (turns: Turn[], measure: Measure): number[] =>
  turns.map((turn) => turn[measure]).filter((value) => value !== null);

export const median = (turns: Turn[], measure: Measure) => quantile(measured(turns, measure), 0.5);
export const p95 = (turns: Turn[], measure: Measure) => quantile(measured(turns, measure), 0.95);

/** The middle one of `above / below`, for answers that have both. */
export function ratio(turns: Turn[], above: Measure, below: Measure): number | null {
  const values = turns.flatMap((turn) => {
    const [top, bottom] = [turn[above], turn[below]];
    return top === null || !bottom ? [] : [top / bottom];
  });
  return quantile(values, 0.5);
}

export function parts(turn: Turn): Parts | null {
  const { turn_after: hearing, ttft: thinking, ttfa: speaking, answer_after: whole } = turn;
  if (hearing === null || thinking === null || speaking === null || whole === null) return null;
  return { hearing, thinking, speaking, rest: Math.max(0, whole - hearing - thinking - speaking) };
}

export const total = (of: Parts) => of.hearing + of.thinking + of.rest + of.speaking;

function averageParts(turns: Turn[]): Parts | null {
  const all = turns.map(parts).filter((one) => one !== null);
  if (!all.length) return null;
  const mean = (name: keyof Parts) => average(all.map((one) => one[name]))!;
  return {
    hearing: mean("hearing"),
    thinking: mean("thinking"),
    rest: mean("rest"),
    speaking: mean("speaking"),
  };
}

/** One entry for each combination of models, the fastest first. */
export function setups(turns: Turn[]): Setup[] {
  const groups = groupBy(turns, (turn) =>
    [turn.stt_model, turn.llm_model, turn.tts_model].join(" + "),
  );
  return [...groups]
    .map(([key, own]) => ({
      key,
      stt: own[0]!.stt_model,
      llm: own[0]!.llm_model,
      tts: own[0]!.tts_model,
      turns: own,
      parts: averageParts(own),
    }))
    .sort(
      (a, b) =>
        (median(a.turns, "answer_after") ?? Infinity) -
        (median(b.turns, "answer_after") ?? Infinity),
    );
}

export const isInUse = (setup: Setup, inUse: InUse) =>
  setup.stt === inUse.stt && setup.llm === inUse.llm && setup.tts === inUse.tts;

export type ModelKind = "stt_model" | "llm_model" | "tts_model";

/** Every model of one kind with its answers, in the order of the alphabet. */
export const byModel = (turns: Turn[], kind: ModelKind): [string, Turn[]][] =>
  [...groupBy(turns, (turn) => turn[kind])]
    .filter(([name]) => name)
    .sort(([a], [b]) => a.localeCompare(b));

function groupBy(turns: Turn[], name: (turn: Turn) => string): Map<string, Turn[]> {
  const groups = new Map<string, Turn[]>();
  for (const turn of turns) {
    const key = name(turn);
    groups.set(key, [...(groups.get(key) ?? []), turn]);
  }
  return groups;
}

/** Round marks for an axis that starts at 0 and reaches at least `highest`. */
export function ticks(highest: number): number[] {
  const rough = Math.max(highest, 0.001) / 5;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = power * ([1, 2, 5, 10].find((size) => size * power >= rough) ?? 10);
  const count = Math.ceil(highest / step - 1e-9) || 1;
  return Array.from({ length: count + 1 }, (_, index) => Number((index * step).toPrecision(6)));
}

export const NOTHING = "–";

export const seconds = (value: number | null) =>
  value === null ? NOTHING : `${value.toFixed(2)} s`;
export const percent = (value: number | null) =>
  value === null ? NOTHING : `${Math.round(value * 100)}%`;
export const times = (value: number | null) => (value === null ? NOTHING : `${value.toFixed(1)}×`);
export const whole = (value: number | null) =>
  value === null ? NOTHING : Math.round(value).toLocaleString("en-GB");

const COLUMNS = [
  "at", "source", "call_id", "stt_model", "llm_model", "tts_model", "words_after", "turn_after",
  "answer_after", "stt_time", "stt_sound", "word_errors", "ttft", "llm_time", "tokens_in",
  "tokens_out", "ttfa", "tts_time", "tts_sound",
] as const satisfies readonly (keyof Turn)[];

/** All numbers for a spreadsheet. */
export function csv(turns: Turn[]): string {
  const cell = (value: string | number | null) => {
    const text = typeof value === "number" ? String(Number(value.toFixed(4))) : (value ?? "");
    return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  const rows = turns.map((turn) => COLUMNS.map((name) => cell(turn[name])).join(","));
  return [COLUMNS.join(","), ...rows].join("\r\n") + "\r\n";
}
