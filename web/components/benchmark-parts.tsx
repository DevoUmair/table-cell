import { useState } from "react";

import type { InUse, Turn } from "../lib/api";
import {
  average, measured, median, NOTHING, p95, percent, quantile, ratio, seconds, type Setup,
  times, whole,
} from "../lib/benchmark";
import { stamp } from "../lib/time";
import { SetupName } from "./benchmark-charts";
import styles from "./benchmark-page.module.css";

/** The three models that .env names now, and the lines that change them. */
export function InUseCards({ inUse }: { inUse: InUse }) {
  const cards = [
    {
      color: styles.hearing,
      job: "Hears",
      kind: "STT",
      model: inUse.stt,
      line: "STT_MODEL",
      also: inUse.stt === "tinyasr" ? "or a Whisper model, see below" : "or tinyasr",
    },
    {
      color: styles.thinking,
      job: "Thinks",
      kind: "LLM",
      model: inUse.llm,
      line: "LLM_MODEL",
      also: inUse.llm_next.length
        ? `When it fails: ${inUse.llm_next.join(", then ")}`
        : "no second model",
    },
    {
      color: styles.speaking,
      job: "Speaks",
      kind: "TTS",
      model: inUse.tts,
      line: "TTS_MODEL",
      also: inUse.tts === "pocket-tts" ? "or kokoro" : "or pocket-tts",
    },
  ];
  return (
    <section className={styles.inUse} aria-label="Models in use now">
      {cards.map((card) => (
        <div key={card.kind} className={styles.card}>
          <p className={styles.job}>
            <i className={card.color} />
            {card.job} <small>{card.kind}</small>
            <code>{card.line}</code>
          </p>
          <strong>{card.model}</strong>
          <small>{card.also}</small>
        </div>
      ))}
    </section>
  );
}

/** The numbers of one setup, in the order in which an answer comes about. */
export function SetupDetail({
  setups,
  shown,
  inUse,
  source,
  onChoose,
}: {
  setups: Setup[];
  shown: Setup;
  inUse: Setup | undefined;
  source: Turn["source"];
  onChoose: (key: string) => void;
}) {
  const { turns } = shown;
  const within = (name: "turn_after" | "ttft" | "ttfa") => `95% within ${seconds(p95(turns, name))}`;
  const tiles = [
    {
      name: "Guest has finished",
      value: seconds(median(turns, "turn_after")),
      note: within("turn_after"),
    },
    { name: "TTFT", value: seconds(median(turns, "ttft")), note: within("ttft") },
    { name: "TTFA", value: seconds(median(turns, "ttfa")), note: within("ttfa") },
    {
      name: "Words heard wrong",
      value: percent(average(measured(turns, "word_errors"))),
      note: source === "call" ? "known only for test runs" : "of all words said",
    },
    {
      name: "Answers",
      value: whole(turns.length),
      note: turns.length < 20 ? "few, so take 95% with care" : "measured",
    },
  ];
  return (
    <section className={`${styles.card} ${styles.detail}`}>
      <div className={styles.hero}>
        <h2>Full answer</h2>
        <p className={styles.big}>{seconds(median(turns, "answer_after"))}</p>
        <p>
          Half of the answers start within this time, 95% within{" "}
          {seconds(p95(turns, "answer_after"))}. The fastest took{" "}
          {seconds(quantile(measured(turns, "answer_after"), 0))}.
        </p>
      </div>
      <div className={styles.side}>
        <label>
          Setup
          <select value={shown.key} onChange={(event) => onChoose(event.target.value)}>
            {setups.map((setup) => (
              <option key={setup.key} value={setup.key}>
                {setup.key}
                {setup === inUse ? " (in use)" : ""}
              </option>
            ))}
          </select>
        </label>
        <dl className={styles.tiles}>
          {tiles.map((tile) => (
            <div key={tile.name}>
              <dt>{tile.name}</dt>
              <dd>{tile.value}</dd>
              <dd>{tile.note}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

export function SetupTable({ setups, inUse }: { setups: Setup[]; inUse: Setup | undefined }) {
  return (
    <section className={styles.card}>
      <h2>All numbers</h2>
      <p className={styles.soft}>
        “Middle” is the median. With fewer than 20 answers, “95%” is close to the slowest one.
      </p>
      <div className="scroll">
        <table className={styles.table}>
          <thead>
            <tr>
              <th rowSpan={2}>Setup</th>
              <th rowSpan={2} className="number">Answers</th>
              <th colSpan={2} className={styles.group}>Full answer</th>
              <th colSpan={3} className={styles.group}><i className={styles.hearing} />STT</th>
              <th colSpan={4} className={styles.group}><i className={styles.thinking} />LLM</th>
              <th colSpan={3} className={styles.group}><i className={styles.speaking} />TTS</th>
            </tr>
            <tr>
              {[
                "Middle", "95%",
                "Finished", "Words", "Wrong",
                "TTFT", "95%", "Written", "Tokens out",
                "TTFA", "95%", "Speed",
              ].map((name, index) => (
                <th key={index} className="number">{name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {setups.map((setup) => {
              const { turns } = setup;
              const cells = [
                seconds(median(turns, "answer_after")),
                seconds(p95(turns, "answer_after")),
                seconds(median(turns, "turn_after")),
                seconds(median(turns, "words_after")),
                percent(average(measured(turns, "word_errors"))),
                seconds(median(turns, "ttft")),
                seconds(p95(turns, "ttft")),
                seconds(median(turns, "llm_time")),
                whole(median(turns, "tokens_out")),
                seconds(median(turns, "ttfa")),
                seconds(p95(turns, "ttfa")),
                times(ratio(turns, "tts_sound", "tts_time")),
              ];
              return (
                <tr key={setup.key}>
                  <td><SetupName setup={setup} inUse={inUse} /></td>
                  <td className="number">{turns.length}</td>
                  {cells.map((cell, index) => (
                    <td key={index} className="number">{cell}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const FIRST_ROWS = 10;
const MORE_ROWS = 200;

export function AnswerTable({ turns, timezone }: { turns: Turn[]; timezone: string }) {
  const [open, setOpen] = useState(false);
  const rows = turns.slice(0, open ? MORE_ROWS : FIRST_ROWS);
  return (
    <section className={styles.card}>
      <h2>Latest answers</h2>
      <div className="scroll">
        <table className={styles.table}>
          <thead>
            <tr>
              <th>Time</th>
              <th>STT</th>
              <th>LLM</th>
              <th>TTS</th>
              {["Finished", "TTFT", "TTFA", "Full answer", "Wrong words", "Tokens in", "out"].map(
                (name) => (
                  <th key={name} className="number">{name}</th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((turn) => (
              <tr key={turn.id}>
                <td>{stamp(turn.at, timezone)}</td>
                <td>{turn.stt_model}</td>
                <td>{turn.llm_model || NOTHING}</td>
                <td>{turn.tts_model}</td>
                <td className="number">{seconds(turn.turn_after)}</td>
                <td className="number">{seconds(turn.ttft)}</td>
                <td className="number">{seconds(turn.ttfa)}</td>
                <td className="number"><b>{seconds(turn.answer_after)}</b></td>
                <td className="number">{percent(turn.word_errors)}</td>
                <td className="number">{whole(turn.tokens_in)}</td>
                <td className="number">{whole(turn.tokens_out)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {turns.length > FIRST_ROWS && (
        <button onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? "Show less" : `Show ${Math.min(turns.length, MORE_ROWS)} of ${turns.length}`}
        </button>
      )}
    </section>
  );
}

export function HowTo() {
  return (
    <section className={`${styles.card} ${styles.how}`}>
      <div>
        <h2>Compare other models</h2>
        <p>
          A recorded guest says seven sentences to the agent. Everything is real except that no
          booking is saved. Keep the voice server running.
        </p>
        <pre>
          <code>uv run tablecall benchmark --stt tinyasr whisper-base.en</code>
        </pre>
      </div>
      <div>
        <h2>Switch the models in use</h2>
        <p>Change these lines in .env, then restart the agent and the API.</p>
        <pre>
          <code>{"STT_MODEL=whisper-base.en\nTTS_MODEL=pocket-tts"}</code>
        </pre>
        <small>
          STT: tinyasr, whisper-tiny.en, whisper-base.en, whisper-small.en or
          groq/whisper-large-v3-turbo. TTS: pocket-tts or kokoro.
        </small>
      </div>
    </section>
  );
}

const WORDS = [
  ["Full answer", "From the guest’s last word to the first sound of the answer. This is what a guest feels."],
  ["Finished", "From the last word until the agent is sure that the guest has finished. It contains a pause of about 0.6 s, so that nobody is interrupted."],
  ["TTFT", "Time to first token. From the question to the first word that the language model writes."],
  ["TTFA", "Time to first audio. From the text to the first sound of the voice."],
  ["Words heard wrong", "Words that are wrong, missing or too many, as a share of the words that were said."],
  ["Speed", "Seconds of speech that the voice makes in one second. Below 1× it would stutter."],
] as const;

export function Glossary() {
  return (
    <section className={styles.card}>
      <h2>What the words mean</h2>
      <dl className={styles.words}>
        {WORDS.map(([word, meaning]) => (
          <div key={word}>
            <dt>{word}</dt>
            <dd>{meaning}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
