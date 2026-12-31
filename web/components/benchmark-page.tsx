"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, type Benchmark, type Turn } from "../lib/api";
import { csv, isInUse, setups } from "../lib/benchmark";
import styles from "./benchmark-page.module.css";
import { AnswerDots, FlowChart, ModelPanels } from "./benchmark-charts";
import { AnswerTable, Glossary, HowTo, InUseCards, SetupDetail, SetupTable } from "./benchmark-parts";
import { SignIn } from "./sign-in";

const PERIODS = [
  { days: 7, name: "Last 7 days" },
  { days: 30, name: "Last 30 days" },
  { days: 90, name: "Last 90 days" },
  { days: null, name: "All time" },
];

/** How fast the agent answers, for each combination of models. Behind the staff password. */
export function BenchmarkPage() {
  const [days, setDays] = useState<number | null>(30);
  const [report, setReport] = useState<Benchmark | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(true);
  const newest = useRef(0);

  const load = useCallback(async () => {
    const mine = ++newest.current;
    setBusy(true);
    try {
      const next = await api.benchmark(days);
      // The person may have picked another period while this one was loading.
      if (mine !== newest.current) return;
      setReport(next);
      setSignedOut(false);
      setProblem("");
    } catch (error) {
      if (mine !== newest.current) return;
      if (error instanceof ApiError && error.status === 401) setSignedOut(true);
      else setProblem((error as Error).message);
    }
    setBusy(false);
  }, [days]);

  useEffect(() => void load(), [load]);

  if (signedOut) return <SignIn title="Benchmark" onSignedIn={load} />;
  return (
    <>
      <header className="bar">
        <strong className={styles.brand}>Tablecell benchmark</strong>
        <a className="button" href="/staff">
          Bookings
        </a>
        <a className="button" href="/" target="_blank">
          Open call page
        </a>
      </header>
      <main className={styles.page} aria-busy={busy}>
        {problem && (
          <p className="error" role="alert">
            {problem} <button onClick={load}>Try again</button>
          </p>
        )}
        {report && (
          <Report report={report} days={days} onDays={setDays} onReload={load} busy={busy} />
        )}
      </main>
    </>
  );
}

function Report({
  report,
  days,
  onDays,
  onReload,
  busy,
}: {
  report: Benchmark;
  days: number | null;
  onDays: (days: number | null) => void;
  onReload: () => void;
  busy: boolean;
}) {
  const [picked, setPicked] = useState<Turn["source"] | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);

  const counts = { benchmark: 0, call: 0 };
  for (const turn of report.turns) counts[turn.source] += 1;
  const source = picked ?? (counts.benchmark || !counts.call ? "benchmark" : "call");
  const turns = report.turns.filter((turn) => turn.source === source);
  const all = setups(turns);
  const inUse = all.find((setup) => isInUse(setup, report.in_use));
  const shown = all.find((setup) => setup.key === chosen) ?? inUse ?? all[0];

  return (
    <>
      <div className={styles.head}>
        <div>
          <h1>How long does a guest wait?</h1>
          <p>Every answer is timed from the guest’s last word to the agent’s first sound.</p>
        </div>
        <div className={styles.filters}>
          <div className={styles.switch} role="group" aria-label="Which answers">
            <button aria-pressed={source === "benchmark"} onClick={() => setPicked("benchmark")}>
              Test runs <small>{counts.benchmark}</small>
            </button>
            <button aria-pressed={source === "call"} onClick={() => setPicked("call")}>
              Real calls <small>{counts.call}</small>
            </button>
          </div>
          <select
            aria-label="Period"
            value={days ?? ""}
            onChange={(event) => onDays(event.target.value ? Number(event.target.value) : null)}
          >
            {PERIODS.map((period) => (
              <option key={period.name} value={period.days ?? ""}>
                {period.name}
              </option>
            ))}
          </select>
          <button onClick={onReload} disabled={busy}>
            Refresh
          </button>
          <button onClick={() => download(turns, source)} disabled={!turns.length}>
            Download CSV
          </button>
        </div>
      </div>

      <InUseCards inUse={report.in_use} />

      {shown ? (
        <>
          <SetupDetail
            setups={all}
            shown={shown}
            inUse={inUse}
            source={source}
            onChoose={setChosen}
          />
          <FlowChart setups={all} inUse={inUse} />
          <ModelPanels turns={turns} inUse={report.in_use} source={source} />
          <AnswerDots setups={all} inUse={inUse} timezone={report.timezone} />
          <SetupTable setups={all} inUse={inUse} />
          <AnswerTable turns={turns} timezone={report.timezone} />
        </>
      ) : (
        <section className={`${styles.card} ${styles.empty}`}>
          <h2>{source === "call" ? "No calls in this period" : "No test runs in this period"}</h2>
          <p>
            {source === "call"
              ? "Make a call from the call page. Its times appear here about 20 seconds after it has ended."
              : "Start a test run with the command below. It takes one to two minutes for each setup."}
          </p>
        </section>
      )}
      <HowTo />
      <Glossary />
    </>
  );
}

function download(turns: Turn[], source: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([csv(turns)], { type: "text/csv" }));
  link.download = `tablecell-benchmark-${source}.csv`;
  link.click();
  URL.revokeObjectURL(link.href);
}
