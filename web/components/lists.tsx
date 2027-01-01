import type { Call, Message } from "../lib/api";
import { duration, stamp } from "../lib/time";

const OUTCOME: Record<string, string> = {
  in_progress: "On the line",
  booked: "Booked",
  changed: "Changed a booking",
  cancelled: "Cancelled a booking",
  ordered: "Ordered food",
  order_changed: "Changed an order",
  order_cancelled: "Cancelled an order",
  message: "Left a message",
  transferred: "Passed to staff",
  no_action: "Only asked",
  refused: "Over the daily limit",
  failed: "Technical problem",
};

export function MessageList({
  messages,
  timezone,
  onDone,
}: {
  messages: Message[];
  timezone: string;
  onDone: (id: number) => void;
}) {
  const open = messages.filter((message) => !message.done_at);
  return (
    <section className="list">
      <h2>To call back</h2>
      {open.length === 0 && <p className="nothing">No messages are waiting.</p>}
      <ul>
        {open.map((message) => (
          <li key={message.id}>
            <p>{message.body}</p>
            <small>
              {message.guest_name}
              {message.phone && (
                <>
                  , <a href={`tel:${message.phone}`}>{message.phone}</a>
                </>
              )}
              , {stamp(message.created_at, timezone)}
            </small>
            <button onClick={() => onDone(message.id)}>Done</button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function CallList({ calls, timezone }: { calls: Call[]; timezone: string }) {
  return (
    <section className="list">
      <h2>Calls</h2>
      {calls.length === 0 ? (
        <p className="nothing">No calls yet.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Caller</th>
                <th>Result</th>
                <th className="number">Length</th>
                <th className="number" title="Middle wait between the caller's words and the answer">
                  Wait
                </th>
                <th className="model" title="Speech recognition">STT</th>
                <th title="Language model">LLM</th>
                <th title="Voice">TTS</th>
              </tr>
            </thead>
            <tbody>
              {calls.map((call) => (
                <tr key={call.id}>
                  <td>{stamp(call.started_at, timezone)}</td>
                  <td>{call.channel === "browser" ? "Web call" : (call.caller_phone ?? "Hidden")}</td>
                  <td>{OUTCOME[call.outcome] ?? call.outcome}</td>
                  <td className="number">
                    {call.ended_at ? duration(call.started_at, call.ended_at) : ""}
                  </td>
                  <td className="number">
                    {call.median_delay === null ? "" : `${call.median_delay.toFixed(1)} s`}
                  </td>
                  <td className="model">{call.stt_model}</td>
                  <td>{call.llm_models?.join(", ")}</td>
                  <td>{call.tts_model}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
