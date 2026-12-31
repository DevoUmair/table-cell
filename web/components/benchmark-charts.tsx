import { type FocusEvent, type PointerEvent, type ReactNode, useState } from "react";

import type { InUse, Turn } from "../lib/api";
import {
  byModel, measured, median, type ModelKind, p95, type Parts, percent, ratio, seconds, type Setup,
  ticks, times, total,
} from "../lib/benchmark";
import { stamp } from "../lib/time";
import styles from "./benchmark-page.module.css";

export const PARTS: { name: keyof Parts; label: string; who: string }[] = [
  { name: "hearing", label: "Guest has finished", who: "STT and a short pause" },
  { name: "thinking", label: "First word", who: "LLM, TTFT" },
  { name: "rest", label: "Rest of the sentence", who: "LLM and looking up tables" },
  { name: "speaking", label: "First sound", who: "TTS, TTFA" },
];

type Tip = { x: number; y: number; body: ReactNode };

/** A small box beside the pointer, or above the part that the keyboard has reached. */
function useTip() {
  const [tip, setTip] = useState<Tip | null>(null);
  const hide = () => setTip(null);
  const show = (x: number, y: number, body: ReactNode) => setTip({ x, y, body });
  const on = (body: ReactNode) => ({
    tabIndex: 0,
    onPointerMove: (event: PointerEvent) => show(event.clientX, event.clientY, body),
    onPointerLeave: hide,
    onFocus: (event: FocusEvent) => {
      const box = event.currentTarget.getBoundingClientRect();
      show(box.left + Math.min(box.width / 2, 200), box.top, body);
    },
    onBlur: hide,
  });
  const box = tip && (
    <div
      className={styles.tip}
      style={{
        left: Math.min(Math.max(tip.x, 150), document.documentElement.clientWidth - 150),
        top: tip.y,
        translate: tip.y < 220 ? "-50% 18px" : "-50% calc(-100% - 12px)",
      }}
    >
      {tip.body}
    </div>
  );
  return { on, show, hide, box };
}

export function SetupName({ setup, inUse }: { setup: Setup; inUse: Setup | undefined }) {
  return (
    <div className={styles.name}>
      <b>{setup.stt}</b>
      <span>{setup.llm || "no language model"}</span>
      <span>{setup.tts}</span>
      {setup === inUse && <InUseChip />}
    </div>
  );
}

const InUseChip = () => <i className={styles.chip}>in use</i>;

export function PartsLegend() {
  return (
    <ul className={styles.legend}>
      {PARTS.map((part) => (
        <li key={part.name}>
          <i className={styles[part.name]} />
          {part.label} <small>({part.who})</small>
        </li>
      ))}
    </ul>
  );
}

function Axis({ marks, unit }: { marks: number[]; unit: string }) {
  const highest = marks.at(-1)!;
  return (
    <div className={styles.axis} aria-hidden="true">
      <div className={styles.plot}>
        {marks.map((mark) => (
          <span key={mark} style={{ left: `${(mark / highest) * 100}%` }}>
            {mark}
            {unit}
          </span>
        ))}
      </div>
    </div>
  );
}

function Lines({ marks }: { marks: number[] }) {
  return marks.map((mark) => (
    <i key={mark} className={styles.line} style={{ left: `${(mark / marks.at(-1)!) * 100}%` }} />
  ));
}

/** The whole way of an average answer, one bar for each setup. */
export function FlowChart({ setups, inUse }: { setups: Setup[]; inUse: Setup | undefined }) {
  const tip = useTip();
  const rows = setups
    .filter((setup) => setup.parts)
    .sort((a, b) => total(a.parts!) - total(b.parts!));
  if (!rows.length) return null;
  const marks = ticks(Math.max(...rows.map((setup) => total(setup.parts!))));
  const highest = marks.at(-1)!;
  return (
    <section className={styles.card}>
      <h2>Where the time goes</h2>
      <p className={styles.soft}>The average answer of each setup, the fastest first.</p>
      <PartsLegend />
      <div className={styles.rows}>
        {rows.map((setup) => {
          const parts = setup.parts!;
          const body = (
            <>
              <b>{seconds(total(parts))} on average</b>
              {PARTS.map((part) => (
                <span key={part.name}>
                  <i className={styles[part.name]} />
                  {part.label}
                  <b>{seconds(parts[part.name])}</b>
                </span>
              ))}
            </>
          );
          return (
            <div key={setup.key} className={styles.row}>
              <SetupName setup={setup} inUse={inUse} />
              <div
                className={styles.plot}
                role="img"
                aria-label={`${setup.key}: ${seconds(total(parts))}. ${PARTS.map(
                  (part) => `${part.label} ${seconds(parts[part.name])}`,
                ).join(", ")}`}
                {...tip.on(body)}
              >
                <Lines marks={marks} />
                <div
                  className={styles.stack}
                  style={{ width: `${(total(parts) / highest) * 100}%` }}
                >
                  {PARTS.map((part) => (
                    <i
                      key={part.name}
                      className={styles[part.name]}
                      style={{ flexGrow: parts[part.name] }}
                    />
                  ))}
                </div>
                <span
                  className={styles.value}
                  style={{ left: `${(total(parts) / highest) * 100}%` }}
                >
                  {seconds(total(parts))}
                </span>
              </div>
            </div>
          );
        })}
        <Axis marks={marks} unit=" s" />
      </div>
      {tip.box}
    </section>
  );
}

type Question = {
  title: string;
  note: string;
  value: (turns: Turn[]) => number | null;
  show: (value: number | null) => string;
  more?: (turns: Turn[]) => string;
  missing?: string;
};

const PANELS: {
  kind: ModelKind;
  use: "stt" | "llm" | "tts";
  title: string;
  color: string;
  questions: Question[];
}[] = [
  {
    kind: "stt_model",
    use: "stt",
    title: "Speech recognition (STT)",
    color: "hearing",
    questions: [
      {
        title: "Words ready",
        note: "after the guest’s last word",
        value: (turns) => median(turns, "words_after"),
        show: seconds,
        more: (turns) => {
          const speed = ratio(turns, "stt_time", "stt_sound");
          return [
            `95% within ${seconds(p95(turns, "words_after"))}`,
            speed === null
              ? "reads while the guest speaks"
              : `needs ${speed.toFixed(2)} s for one second of speech`,
          ].join(", ");
        },
      },
      {
        title: "Words heard wrong",
        note: "less is better",
        value: (turns) => {
          const errors = measured(turns, "word_errors");
          return errors.length ? errors.reduce((sum, one) => sum + one, 0) / errors.length : null;
        },
        show: percent,
        missing: "Known only for test runs, where the right words are known.",
      },
    ],
  },
  {
    kind: "llm_model",
    use: "llm",
    title: "Language model (LLM)",
    color: "thinking",
    questions: [
      {
        title: "First token (TTFT)",
        note: "after the question was sent",
        value: (turns) => median(turns, "ttft"),
        show: seconds,
        more: (turns) => `95% within ${seconds(p95(turns, "ttft"))}`,
      },
      {
        title: "Answer written to the end",
        note: "all requests for one answer",
        value: (turns) => median(turns, "llm_time"),
        show: seconds,
        more: (turns) =>
          `about ${Math.round(median(turns, "tokens_in") ?? 0)} tokens in and ` +
          `${Math.round(median(turns, "tokens_out") ?? 0)} out`,
      },
    ],
  },
  {
    kind: "tts_model",
    use: "tts",
    title: "Voice (TTS)",
    color: "speaking",
    questions: [
      {
        title: "First sound (TTFA)",
        note: "after the text was sent",
        value: (turns) => median(turns, "ttfa"),
        show: seconds,
        more: (turns) => `95% within ${seconds(p95(turns, "ttfa"))}`,
      },
      {
        title: "Speech made per second",
        note: "below 1× the voice would stutter",
        value: (turns) => ratio(turns, "tts_sound", "tts_time"),
        show: times,
      },
    ],
  },
];

/** The three models on their own, so that one of them can be judged without the others. */
export function ModelPanels({
  turns,
  inUse,
  source,
}: {
  turns: Turn[];
  inUse: InUse;
  source: Turn["source"];
}) {
  const tip = useTip();
  return (
    <div className={styles.panels}>
      {PANELS.map((panel) => {
        const models = byModel(turns, panel.kind);
        return (
          <section key={panel.kind} className={styles.card}>
            <h2>{panel.title}</h2>
            {panel.questions.map((question) => {
              const values = models.map(([name, own]) => ({ name, own, value: question.value(own) }));
              const highest = Math.max(...values.map(({ value }) => value ?? 0)) || 1;
              const empty = values.every(({ value }) => value === null);
              return (
                <div key={question.title} className={styles.question}>
                  <h3>
                    {question.title} <small>{question.note}</small>
                  </h3>
                  {empty && question.missing && source === "call" ? (
                    <p className={styles.soft}>{question.missing}</p>
                  ) : (
                    values.map(({ name, own, value }) => {
                      const more = question.more?.(own);
                      return (
                        <div
                          key={name}
                          className={styles.model}
                          role="img"
                          aria-label={`${name}: ${question.show(value)}${more ? `, ${more}` : ""}`}
                          {...tip.on(
                            <>
                              <b>{name}</b>
                              <span>
                                <i className={styles[panel.color]} />
                                {question.title}
                                <b>{question.show(value)}</b>
                              </span>
                              {more && <span>{more}</span>}
                              <span>{own.length} answers</span>
                            </>,
                          )}
                        >
                          <span className={styles.modelName}>
                            {name}
                            {name === inUse[panel.use] && <InUseChip />}
                          </span>
                          <span className={styles.modelBar}>
                            <i
                              className={styles[panel.color]}
                              style={{ width: `${((value ?? 0) / highest) * 100}%` }}
                            />
                            <b>{question.show(value)}</b>
                          </span>
                        </div>
                      );
                    })
                  )}
                </div>
              );
            })}
          </section>
        );
      })}
      {tip.box}
    </div>
  );
}

// More dots than this only cover each other.
const MOST_DOTS = 300;

/** Every answer as a dot, because a median hides the slow ones. */
export function AnswerDots({
  setups,
  inUse,
  timezone,
}: {
  setups: Setup[];
  inUse: Setup | undefined;
  timezone: string;
}) {
  const tip = useTip();
  const [near, setNear] = useState<number | null>(null);
  const rows = setups
    .map((setup) => ({
      setup,
      dots: setup.turns.filter((turn) => turn.answer_after !== null).slice(0, MOST_DOTS),
    }))
    .filter((row) => row.dots.length);
  if (!rows.length) return null;
  const marks = ticks(Math.max(...rows.flatMap((row) => row.dots.map((dot) => dot.answer_after!))));
  const highest = marks.at(-1)!;
  const cut = rows.some((row) => row.dots.length === MOST_DOTS);

  /** The dot closest to the pointer, so that nobody has to hit it exactly. */
  function move(event: PointerEvent, dots: Turn[]) {
    const box = event.currentTarget.getBoundingClientRect();
    const at = ((event.clientX - box.left) / box.width) * highest;
    const dot = dots.reduce((best, one) =>
      Math.abs(one.answer_after! - at) < Math.abs(best.answer_after! - at) ? one : best,
    );
    setNear(dot.id);
    tip.show(
      box.left + (dot.answer_after! / highest) * box.width,
      box.top,
      <>
        <b>{seconds(dot.answer_after)}</b>
        <span>{stamp(dot.at, timezone)}</span>
        <span>
          <i className={styles.hearing} /> Guest has finished <b>{seconds(dot.turn_after)}</b>
        </span>
        <span>
          <i className={styles.thinking} /> TTFT <b>{seconds(dot.ttft)}</b>
        </span>
        <span>
          <i className={styles.speaking} /> TTFA <b>{seconds(dot.ttfa)}</b>
        </span>
      </>,
    );
  }

  return (
    <section className={styles.card}>
      <h2>Every answer</h2>
      <p className={styles.soft}>
        One dot for each answer, from the last word to the first sound. The line marks the middle
        one.{cut && ` Only the newest ${MOST_DOTS} of each setup are drawn.`}
      </p>
      <div className={styles.rows}>
        {rows.map(({ setup, dots }) => {
          const middle = median(setup.turns, "answer_after")!;
          return (
            <div key={setup.key} className={styles.row}>
              <SetupName setup={setup} inUse={inUse} />
              <div
                className={`${styles.plot} ${styles.dots}`}
                role="img"
                aria-label={`${setup.key}: ${dots.length} answers, the middle one after ${seconds(middle)}`}
                onPointerMove={(event) => move(event, dots)}
                onPointerLeave={() => {
                  setNear(null);
                  tip.hide();
                }}
              >
                <Lines marks={marks} />
                {dots.map((dot) => (
                  <i
                    key={dot.id}
                    className={dot.id === near ? `${styles.dot} ${styles.near}` : styles.dot}
                    style={{
                      left: `${(dot.answer_after! / highest) * 100}%`,
                      top: `calc(50% + ${((dot.id % 3) - 1) * 6}px)`,
                    }}
                  />
                ))}
                <i className={styles.middle} style={{ left: `${(middle / highest) * 100}%` }} />
              </div>
            </div>
          );
        })}
        <Axis marks={marks} unit=" s" />
      </div>
      {tip.box}
    </section>
  );
}
