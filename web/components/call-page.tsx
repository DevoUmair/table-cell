"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";

import { api, type About } from "../lib/api";
import { type Line, useCall } from "../lib/use-call";
import styles from "./call-page.module.css";
import { CallPanel, MenuButton } from "./call-panel";

/** The page for guests: press one button, and talk. Nobody signs in here. */
export function CallPage() {
  const call = useCall();
  const [about, setAbout] = useState<About | null>(null);
  const inCall = call.phase === "connecting" || call.phase === "talking";
  const seconds = useSeconds(call.phase === "talking");

  useEffect(() => {
    // The page also works without the name, so a failure here is not shown.
    api.about().then(setAbout, () => {});
  }, []);

  let status = "";
  if (call.phase === "connecting") status = "Connecting";
  else if (call.phase === "ended") status = "Call ended";
  else if (call.phase === "talking") {
    if (call.agent === "speaking") status = "Speaking";
    else if (call.muted) status = "Your microphone is off";
    else status = call.agent === "thinking" ? "Thinking" : "Listening";
  }

  return (
    <div className={styles.page} data-phase={call.phase}>
      <header className={styles.header}>
        <strong>{about?.name}</strong>
        <span>{call.branch ?? about?.branches.map(({ name }) => name).join(", ")}</span>
        {call.models && (
          <dl className={styles.models} aria-label="Models of this call">
            <div>
              <dt>STT</dt>
              <dd>{call.models.stt}</dd>
            </div>
            <div>
              <dt>LLM</dt>
              <dd>{call.models.llm}</dd>
            </div>
            <div>
              <dt>TTS</dt>
              <dd>{call.models.tts}</dd>
            </div>
          </dl>
        )}
      </header>

      <main className={styles.main}>
        <section className={styles.stage}>
          {call.phase === "idle" && (
            <div className={styles.intro}>
              <h1>Book a table or order food by talking</h1>
              <Examples />
            </div>
          )}
          <Orb
            level={call.level}
            live={call.phase === "talking"}
            state={inCall ? (call.phase === "connecting" ? "connecting" : call.agent) : "still"}
          >
            {call.phase === "idle" && (
              <button
                className={styles.start}
                onClick={call.start}
                disabled={about?.calls === false}
              >
                <PhoneIcon /> Start call
              </button>
            )}
          </Orb>
          <p className={styles.status} role="status">
            {status}
          </p>
          {call.error && (
            <p className={styles.error} role="alert">
              {call.error}
            </p>
          )}
          {call.phase === "idle" && (
            <p className={styles.note}>
              {about?.calls === false
                ? "Calls from this page are turned off now. Please phone the restaurant."
                : "You will talk to an AI assistant. It can also tell you where your order is."}
            </p>
          )}
          {call.phase === "idle" && <MenuButton />}
        </section>
        {call.phase !== "idle" && (
          <div className={styles.talk}>
            <CallPanel
              ticket={call.ticket}
              show={call.phase === "talking" ? call.show : null}
              branch={call.branch}
              about={about}
              say={call.say}
            />
            <Conversation lines={call.lines} />
          </div>
        )}
      </main>

      {call.phase !== "idle" && (
        <footer className={styles.controls}>
          <span className={styles.time}>{clock(seconds)}</span>
          {inCall ? (
            <>
              <button
                className={styles.round}
                onClick={call.toggleMute}
                disabled={call.phase !== "talking"}
                aria-pressed={call.muted}
                aria-label="Mute microphone"
                title={call.muted ? "Turn the microphone on" : "Turn the microphone off"}
              >
                <MicrophoneIcon off={call.muted} />
              </button>
              <button className={styles.hangUp} onClick={call.hangUp}>
                <PhoneIcon down /> End call
              </button>
            </>
          ) : (
            <button className={styles.again} onClick={call.start}>
              <PhoneIcon /> Call again
            </button>
          )}
        </footer>
      )}
    </div>
  );
}

const EXAMPLES = [
  "What food do you have?",
  "A table for four, tomorrow at half past seven.",
  "Two large chicken kottu for delivery, please.",
  "Where is my order?",
];

/** One thing to say after the other, so that a guest sees what is possible. */
function Examples() {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setShown((now) => (now + 1) % EXAMPLES.length), 3500);
    return () => clearInterval(timer);
  }, []);
  return (
    <p key={shown} className={styles.example}>
      Try “{EXAMPLES[shown]}”
    </p>
  );
}

/** Grows and glows with the sound of the call. */
function Orb({
  level,
  live,
  state,
  children,
}: {
  level: () => number;
  live: boolean;
  state: string;
  children: ReactNode;
}) {
  const orb = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const style = orb.current?.style;
    if (!live || !style) return;
    let shown = 0;
    let frame = requestAnimationFrame(function draw() {
      // Rises fast and falls slowly, which looks like a voice and not like a flicker.
      const now = Math.min(1, level() * 1.6);
      shown += (now - shown) * (now > shown ? 0.35 : 0.08);
      style.setProperty("--level", shown.toFixed(3));
      frame = requestAnimationFrame(draw);
    });
    return () => {
      cancelAnimationFrame(frame);
      style.removeProperty("--level");
    };
  }, [live, level]);

  return (
    <div className={styles.orb} ref={orb} data-state={state}>
      <div className={styles.glow} aria-hidden="true" />
      <div className={styles.ball} aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      {children}
    </div>
  );
}

function Conversation({ lines }: { lines: Line[] }) {
  const box = useRef<HTMLDivElement>(null);
  // Follows the talk, unless the guest has scrolled up to read something again.
  const following = useRef(true);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const follow = () => {
      if (following.current) element.scrollTop = element.scrollHeight;
    };
    follow();
    // Also when the window changes, or when the orb above makes room.
    const resized = new ResizeObserver(follow);
    resized.observe(element);
    return () => resized.disconnect();
  }, [lines]);

  return (
    <div
      className={styles.conversation}
      ref={box}
      onScroll={({ currentTarget: { scrollHeight, scrollTop, clientHeight } }) => {
        following.current = scrollHeight - scrollTop - clientHeight < 60;
      }}
      role="log"
      aria-label="Conversation"
      tabIndex={0}
    >
      <div className={styles.lines}>
        {lines.map((line) => (
          <p key={line.id} className={styles[line.from]} data-final={line.final}>
            <span className={styles.speaker}>
              {line.from === "guest" ? "You: " : "Assistant: "}
            </span>
            {line.text}
          </p>
        ))}
      </div>
    </div>
  );
}

/** Seconds since `running` became true. Keeps the last value when it stops. */
function useSeconds(running: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!running) return;
    const began = Date.now();
    setSeconds(0);
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - began) / 1000)), 500);
    return () => clearInterval(timer);
  }, [running]);
  return seconds;
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function PhoneIcon({ down = false }: { down?: boolean }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className={down ? styles.down : undefined}>
      <path
        fill="currentColor"
        d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1.02z"
      />
    </svg>
  );
}

function MicrophoneIcon({ off }: { off: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
    >
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" />
      {off && <path d="M4 4l16 16" />}
    </svg>
  );
}
