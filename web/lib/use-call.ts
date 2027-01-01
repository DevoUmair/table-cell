import type { LocalAudioTrack, Participant, RemoteAudioTrack, Room } from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "./api";

export type Phase = "idle" | "connecting" | "talking" | "ended";
export type AgentState = "listening" | "thinking" | "speaking";
export type Line = { id: string; from: "guest" | "agent"; text: string; final: boolean };

/** The models of this call, as the agent itself names them. */
export type Models = { stt: string; llm: string; tts: string };

/** The booking or the order of this call, as the agent has understood it so far. */
export type Ticket = {
  kind: "booking" | "order";
  state: "open" | "confirmed" | "cancelled";
  code: string;
  rows: [string, string][];
  lines?: { text: string; quantity: number; note: string; cost: number }[];
  total?: number;
  currency?: string;
};

/** What the agent puts on the page while it talks. */
export type Show =
  | { view: "branches" }
  | { view: "menu"; category: string; only: string[] | null; sold_out: string[] };

type Meter = { calculateVolume: () => number; cleanup: () => Promise<void> };

// Loading a call takes a few seconds. After this long, every place is probably taken.
const WAIT_FOR_AGENT = 25_000;

/** One call from the browser: the microphone, the agent's voice, and what both have said. */
export function useCall() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [agent, setAgent] = useState<AgentState>("listening");
  const [lines, setLines] = useState<Line[]>([]);
  const [models, setModels] = useState<Models | null>(null);
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [show, setShow] = useState<Show | null>(null);
  const [branch, setBranch] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [error, setError] = useState("");

  const room = useRef<Room | null>(null);
  // Counts the calls, so that a call which was stopped while it connected does not come back.
  const current = useRef(0);
  const meters = useRef<{ guest?: Meter; agent?: Meter }>({});

  /** How loud the call is now, from 0 to 1: the louder one of the two sides. */
  const level = useCallback(() => {
    const { guest, agent } = meters.current;
    return Math.max(guest?.calculateVolume() ?? 0, agent?.calculateVolume() ?? 0);
  }, []);

  const close = useCallback(() => {
    current.current += 1;
    for (const meter of Object.values(meters.current)) void meter?.cleanup();
    meters.current = {};
    void room.current?.disconnect();
    room.current = null;
  }, []);

  useEffect(() => close, [close]);

  const start = useCallback(async () => {
    close();
    const mine = current.current;
    const stopped = () => current.current !== mine;
    let microphone: LocalAudioTrack | undefined;
    let answered = false;

    function finish(problem = "") {
      if (stopped()) return;
      close();
      setError(problem);
      setPhase(answered ? "ended" : "idle");
    }

    setPhase("connecting");
    setAgent("listening");
    setLines([]);
    setModels(null);
    setTicket(null);
    setShow(null);
    setBranch(null);
    setMuted(false);
    setError("");
    try {
      if (!navigator.mediaDevices) {
        throw new Error("The browser allows the microphone only on https or on localhost.");
      }
      // Loaded on demand, so that the page itself opens fast.
      const { createAudioAnalyser, createLocalAudioTrack, Room, RoomEvent, Track } = await import(
        "livekit-client"
      );
      // The microphone comes first: without it, no call should be started and counted.
      microphone = await createLocalAudioTrack();
      if (stopped()) return microphone.stop();
      const { url, token } = await api.browserCall();
      if (stopped()) return microphone.stop();

      const call = new Room();
      room.current = call;
      const readModels = ({ attributes: { stt, llm, tts } }: Participant) => {
        if (stt && llm && tts) setModels({ stt, llm, tts });
      };
      const readPage = ({ ticket, show, branch }: Record<string, string>) => {
        if (ticket) setTicket(JSON.parse(ticket) as Ticket | null);
        if (show) setShow(JSON.parse(show) as Show | null);
        if (branch) setBranch(JSON.parse(branch) as string | null);
      };
      call.on(RoomEvent.TrackSubscribed, (track, _, participant) => {
        if (track.kind !== Track.Kind.Audio || stopped()) return;
        document.body.append(track.attach());
        meters.current.agent = createAudioAnalyser(track as RemoteAudioTrack);
        answered = true;
        readModels(participant);
        readPage(participant.attributes);
        setPhase("talking");
      });
      call.on(RoomEvent.TrackUnsubscribed, (track) => {
        for (const element of track.detach()) element.remove();
      });
      call.on(RoomEvent.ParticipantAttributesChanged, (changed, participant) => {
        const state = changed["lk.agent.state"];
        if (participant.isLocal || stopped()) return;
        readModels(participant as Participant);
        readPage(changed);
        if (state === "listening" || state === "thinking" || state === "speaking") setAgent(state);
      });
      call.on(RoomEvent.TranscriptionReceived, (segments, participant) => {
        if (stopped()) return;
        const from = participant?.isLocal ? "guest" : "agent";
        setLines((before) => {
          const next = new Map(before.map((line) => [line.id, line]));
          for (const { id, text, final } of segments) {
            if (text.trim()) next.set(id, { id, from, text, final });
          }
          return [...next.values()];
        });
      });
      call.on(RoomEvent.Disconnected, () => finish());

      await call.connect(url, token);
      await call.localParticipant.publishTrack(microphone);
      if (stopped()) return;
      meters.current.guest = createAudioAnalyser(microphone);
      setTimeout(() => {
        if (!answered) finish("The assistant is busy with other calls. Please try again soon.");
      }, WAIT_FOR_AGENT);
    } catch (problem) {
      microphone?.stop();
      const name = problem instanceof DOMException ? problem.name : "";
      if (name === "NotAllowedError") {
        finish("Your browser blocked the microphone. Allow it for this page, then call again.");
      } else if (name === "NotFoundError") {
        finish("No microphone was found. Connect one, then call again.");
      } else {
        finish((problem as Error).message);
      }
    }
  }, [close]);

  const hangUp = useCallback(() => {
    close();
    setPhase((before) => (before === "talking" ? "ended" : "idle"));
  }, [close]);

  const toggleMute = useCallback(async () => {
    const next = !muted;
    await room.current?.localParticipant.setMicrophoneEnabled(!next);
    setMuted(next);
  }, [muted]);

  /** The same as saying it aloud. The agent stops talking and answers. */
  const say = useCallback((text: string) => {
    if (!room.current) return;
    setLines((before) => [
      ...before,
      { id: `tapped-${before.length}`, from: "guest", text, final: true },
    ]);
    void room.current.localParticipant.sendText(text, { topic: "lk.chat" });
  }, []);

  return {
    phase,
    agent,
    lines,
    models,
    ticket,
    show,
    branch,
    muted,
    error,
    level,
    start,
    hangUp,
    toggleMute,
    say,
  };
}
