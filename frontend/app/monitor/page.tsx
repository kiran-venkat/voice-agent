"use client";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { LiveKitRoom, useDataChannel, useLocalParticipant } from "@livekit/components-react";
import { fetchToken, authHeaders, hasDemoAccess, isDemoAdmin, DEMO_MODE, BACKEND_URL, MONITOR_TOPIC, decodeMonitorEvent, encodeControlMessage, TAKEOVER_REQUEST, TAKEOVER_END, type MonitorEvent, type TranscriptEntry } from "../../lib/livekit";
import { Dot, Summary, niceDate, usePoll, type CallSession } from "../../lib/ui";
import { KnowledgePanel, knowledgeReducer } from "../../lib/knowledge";

const FIELDS = [["name", "Name"], ["reason", "Reason"], ["date", "Date"], ["time_slot", "Time"], ["phone", "Phone"]];
const FLOW = [["listening", "Listening", "Hears the caller", "ok"], ["thinking", "Thinking", "Decides what to say", "warn"], ["speaking", "Speaking", "Answers the caller", "blue"]];
const PARTS = [["eou", "Caller finishes", "--line"], ["llm", "AI thinks", "--blue"], ["tts", "Voice starts", "--ink"]] as const;
const INTENT: Record<string, string> = { booking: "booking", transfer: "wants a person", general: "general" };

interface Turn { eou: number; llm?: number; tts?: number }
interface Feed { ts: string; text: string; c: string }
const total = (t: Turn) => t.eou + (t.llm ?? 0) + (t.tts ?? 0);
const clock = (ms: number) => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

function Dashboard({ call, onReset }: { call: CallSession; onReset: () => void }) {
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [agentState, setAgentState] = useState("initializing");
  const [status, setStatus] = useState("connected");
  const [collected, setCollected] = useState<Record<string, string>>({});
  const [summary, setSummary] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [feed, setFeed] = useState<Feed[]>([{ ts: call.started_at, text: "Call connected", c: "ok" }]);
  const [now, setNow] = useState(() => Date.now());
  const [endedAt, setEndedAt] = useState<number | null>(null);
  const [lookups, onKnowledge] = useReducer(knowledgeReducer, []);
  const logRef = useRef<HTMLDivElement>(null);
  const seen = useRef<Record<string, string>>({});
  const { localParticipant } = useLocalParticipant();
  // Public demo: visitors watch their own call; only an admin may take over.
  const [canTakeOver, setCanTakeOver] = useState(!DEMO_MODE);
  useEffect(() => { if (DEMO_MODE) setCanTakeOver(isDemoAdmin()); }, []);
  const { data: calls } = usePoll<CallSession>("/api/calls", 3000);
  const ended = status === "ended";
  const paused = status === "takeover_active";
  const person = status === "transferring";

  const note = (ts: string, text: string, c = "mute") => setFeed((f) => [{ ts, text, c }, ...f].slice(0, 30));

  useDataChannel(MONITOR_TOPIC, (msg) => {
    const e = decodeMonitorEvent(msg.payload);
    if (!e) return;
    const d = e.data as Record<string, any>;
    // Log a value only when it changes, as the agent repeats some events.
    const changed = (k: string, v: string) => seen.current[k] !== v && ((seen.current[k] = v), true);
    if (e.type === "knowledge_lookup") onKnowledge(e);
    else if (e.type === "transcript" && d.final !== false) setTranscript((p) => [...p, { role: d.role, text: d.text, ts: e.ts }]);
    else if (e.type === "agent_state") setAgentState(d.state);
    else if (e.type === "intent") { if (changed("intent", d.intent)) note(e.ts, `Intent detected: ${INTENT[d.intent] ?? d.intent}`, "blue"); }
    else if (e.type === "booking_update") {
      const v = d.field === "date" ? niceDate(d.value) : String(d.value);
      setCollected((p) => ({ ...p, [d.field]: v }));
      if (changed(d.field, v)) note(e.ts, `${FIELDS.find((f) => f[0] === d.field)?.[1] ?? d.field}: ${v}`);
    } else if (e.type === "call_status") {
      setStatus(d.status);
      if (d.status === "ended") { setEndedAt((t) => t ?? Date.now()); if (d.summary) setSummary(d.summary); }
      if (changed("status", d.status)) {
        if (d.status === "takeover_active") note(e.ts, "You took over", "warn");
        else if (d.status === "ended") note(e.ts, "Call ended");
        else if (d.status === "transferring") note(e.ts, "A person is on the call", "ok");
        else if (d.status === "connected") note(e.ts, "Alex is handling the call", "ok");
      }
    } else if (e.type === "transfer_status") {
      if (d.status === "initiated") note(e.ts, "Calling a person", "warn");
      else if (d.status === "error" || d.status === "declined") note(e.ts, "No one was available", "red");
    } else if (e.type === "turn_metrics") {
      // Stages arrive separately: a new end-of-speech starts a turn, then AI and voice fill it in.
      setTurns((p) => {
        if (d.eou_ms !== undefined) return [...p, { eou: d.eou_ms }].slice(-8);
        const last = p[p.length - 1];
        if (!last) return p;
        if (d.llm_ttft_ms !== undefined && last.llm === undefined) return [...p.slice(0, -1), { ...last, llm: d.llm_ttft_ms }];
        if (d.tts_ttfb_ms !== undefined && last.llm !== undefined && last.tts === undefined) return [...p.slice(0, -1), { ...last, tts: d.tts_ttfb_ms }];
        return p;
      });
    }
  });

  // Fallback: the call record also tells us when the call ended and has the summary.
  useEffect(() => {
    const rec = calls?.find((c) => c.room_name === call.room_name);
    if (rec?.status !== "ended") return;
    setStatus("ended");
    if (rec.ended_at) setEndedAt(new Date(rec.ended_at).getTime());
    if (rec.summary) setSummary(rec.summary);
  }, [calls, call.room_name]);

  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id); }, []);
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" }); }, [transcript]);

  // Taking over pauses the AI only. The watcher's mic and speakers stay off:
  // with both tabs on one laptop they feed back into the caller's mic.
  const toggle = useCallback(() => {
    setStatus(paused ? "connected" : "takeover_active");
    void localParticipant.publishData(encodeControlMessage(paused ? TAKEOVER_END : TAKEOVER_REQUEST), { reliable: true, topic: MONITOR_TOPIC });
  }, [paused, localParticipant]);

  const done = turns.filter((t) => t.tts !== undefined);
  const secs = done.map((t) => total(t) / 1000);
  const max = Math.max(1.5, ...secs);
  const got = FIELDS.filter((f) => collected[f[0]]).length;
  const next = FIELDS.find((f) => !collected[f[0]])?.[0];
  const words = (r: string) => transcript.filter((t) => t.role === r).reduce((a, t) => a + t.text.split(/\s+/).length, 0);
  const wa = words("agent"), wu = words("user"), pa = wa + wu ? Math.round((wa / (wa + wu)) * 100) : 0;

  return (
    <>
      <div className="head"><div><h1>Live monitor</h1><p className="m">Watching <code>{call.room_name}</code></p></div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {ended ? <button onClick={onReset}>Watch another call</button> : <><button className="sec" disabled>Speak to caller</button><span className="soon">Coming soon</span></>}
        </div></div>

      <div className="kpi">
        <div className="card"><span className="m">Call status</span><span className="big">{ended ? "Ended" : paused ? "You" : person ? "Person" : "Live"}</span>
          <span className="s">{ended ? <Dot c="mute">{summary ? "Summary ready" : "Writing summary"}</Dot> : paused ? <Dot c="warn">You are in control</Dot> : person ? <Dot c="ok">Talking to a person</Dot> : <Dot c="ok">Alex is handling it</Dot>}</span></div>
        <div className="card"><span className="m">Call time</span><span className="big">{clock((endedAt ?? now) - new Date(call.started_at).getTime())}</span><span className="s m">Started {new Date(call.started_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</span></div>
        <div className="card"><span className="m">Reply time</span><span className="big">{secs.length ? `${secs[secs.length - 1].toFixed(1)}s` : "Waiting"}</span>
          {secs.length > 1 && <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true"><polyline points={secs.map((s, i) => `${(i / (secs.length - 1)) * 100},${28 - (s / max) * 26}`).join(" ")} fill="none" stroke="var(--blue)" strokeWidth="2" vectorEffect="non-scaling-stroke" /></svg>}
          <span className="s m">{secs.length ? `Average ${(secs.reduce((a, b) => a + b, 0) / secs.length).toFixed(1)}s` : "No replies yet"}</span></div>
        <div className="card" style={{ gridTemplateColumns: "1fr auto", alignItems: "center" }}><div><span className="m">Booking</span><br /><span className="big">{got} of 5</span><br /><span className="s m">details collected</span></div>
          <div className="dial" style={{ "--p": `${got * 20}%` } as React.CSSProperties}><span>{got * 20}%</span></div></div>
      </div>

      <div className="card flow">
        {FLOW.map(([k, t, sub, c]) => <div key={k} className={!ended && !paused && !person && agentState === k ? "on" : ""} style={{ "--c": `var(--${c})` } as React.CSSProperties}><b>{t}</b><span className="s">{sub}</span></div>)}
        <button onClick={toggle} disabled={ended || person || !canTakeOver} title={canTakeOver ? undefined : "Admin only in the public demo"}>{paused ? "Release control" : "Take over"}</button>
      </div>

      {summary && <div className="card sum" style={{ marginBottom: 16 }}><div className="bar"><h2>Call summary</h2><span className="s m">Written by AI after the call</span></div><div className="pad"><Summary text={summary} /></div></div>}

      <div className="mon">
        <div className="col">
          <div className="card"><div className="bar"><h2>Live transcript</h2><span className="s m">{transcript.length} messages</span></div>
            <div className="log" ref={logRef}>{!transcript.length && <p className="m">Waiting for the conversation.</p>}
              {transcript.map((t, i) => <div key={i} className={t.role === "user" ? "u" : "a"}><b>{t.role === "user" ? "Caller" : "Alex"}</b><p>{t.text}</p></div>)}</div></div>
          <div className="card"><div className="bar"><h2>Reply time for each answer</h2><span className="s m">seconds</span></div>
            {done.length ? <><div className="chart">{done.map((t, i) => <div key={i}><span className="s">{(total(t) / 1000).toFixed(1)}</span>{[...PARTS].reverse().map(([k, , c]) => <i key={k} style={{ height: `${((t[k] ?? 0) / 1000 / max) * 68}%`, background: `var(${c})` }} />)}<span className="s m">{i === done.length - 1 ? "Latest" : `Reply ${i + 1}`}</span></div>)}</div>
              <div className="key s">{PARTS.map(([k, l, c]) => <span key={k} className="dot" style={{ "--c": `var(${c})` } as React.CSSProperties}>{l}</span>)}</div></> : <p className="pad m">Appears after Alex answers the caller.</p>}</div>
        </div>
        <div className="col">
          <div className="card"><div className="bar"><h2>Booking details</h2><span className="s m">{got} of 5</span></div><div style={{ padding: "8px 0" }}>
            {FIELDS.map(([k, l]) => <div key={k} className="check"><svg viewBox="0 0 18 18" aria-hidden="true">{collected[k] ? <><circle cx="9" cy="9" r="9" fill="var(--ok)" /><path d="M5 9l3 3 5-6" fill="none" stroke="var(--card)" strokeWidth="2" /></> : <circle cx="9" cy="9" r="8" fill="none" stroke={k === next && !ended ? "var(--warn)" : "var(--line)"} strokeWidth="2" strokeDasharray="4 3" />}</svg><span className="m">{l}</span><span className={collected[k] ? "" : "m"}>{collected[k] ?? (ended ? "Not saved" : "Waiting")}</span></div>)}</div></div>
          <div className="card pad"><h2>Who is talking</h2>{wa + wu ? <><div className="split"><i style={{ width: `${pa}%` }} /><i style={{ width: `${100 - pa}%` }} /></div><div style={{ display: "flex", justifyContent: "space-between" }}><span>Alex {pa}%</span><span>Caller {100 - pa}%</span></div><p className="s m">Share of words in the transcript</p></> : <p className="m">No words yet.</p>}</div>
          <div className="card"><div className="bar"><h2>Activity</h2></div><div className="feed">{feed.slice(0, 9).map((f, i) => <div key={i}><span className="n m">{new Date(f.ts).toLocaleTimeString("en-GB")}</span><Dot c={f.c}>{f.text}</Dot></div>)}</div></div>
        </div>
      </div>

      <KnowledgePanel lookups={lookups} />
    </>
  );
}

/** Dev only (/monitor?fixture=knowledge): replays recorded knowledge_lookup events through
 * the same reducer as the live panel. No LiveKit connection is made in this mode. */
function KnowledgeFixture() {
  const [lookups, onKnowledge] = useReducer(knowledgeReducer, []);
  useEffect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];
    let live = true;
    void import("./knowledge-fixture.json").then(({ default: events }) => {
      if (!live) return;
      (events as MonitorEvent[]).forEach((e, i) => timers.push(setTimeout(() => onKnowledge(e), 400 * (i + 1))));
    });
    return () => { live = false; timers.forEach(clearTimeout); };
  }, []);
  return (
    <>
      <div className="head"><div><h1>Live monitor</h1><p className="m">Fixture mode: replaying recorded <code>knowledge_lookup</code> events. Not connected to a call.</p></div></div>
      <KnowledgePanel lookups={lookups} />
    </>
  );
}

export default function MonitorPage() {
  const [conn, setConn] = useState<{ token: string; url: string; call: CallSession } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [fixture, setFixture] = useState(false);

  // Read the query string after mount (useSearchParams would need a Suspense boundary).
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" && new URLSearchParams(window.location.search).get("fixture") === "knowledge") setFixture(true);
  }, []);

  const connect = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      if (!hasDemoAccess()) { setError("In the public demo you can only watch your own call. Start a call first, then open the monitor."); return; }
      // Each call has its own room, so find the most recent active one.
      const res = await fetch(`${BACKEND_URL}/api/calls`, { headers: authHeaders() });
      if (res.status === 401) { setError("Your demo session has expired. Start a new call first."); return; }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const call = ((await res.json()) as CallSession[]).find((c) => c.status === "active");
      if (!call) { setError("No active call right now. Start a call first, then monitor it."); return; }
      const t = await fetchToken("Watcher", "watcher", call.room_name);
      setConn({ token: t.token, url: t.livekitUrl, call });
    } catch {
      setError(DEMO_MODE ? "Could not reach the demo server. Please try again in a moment." : "Could not connect. Is the backend running on port 8000?");
    } finally {
      setLoading(false);
    }
  }, []);

  if (fixture) return <main className="wrap"><KnowledgeFixture /></main>;
  if (conn) return (
    <main className="wrap"><LiveKitRoom token={conn.token} serverUrl={conn.url} connect audio={false} video={false}><Dashboard key={conn.call.id} call={conn.call} onReset={() => setConn(null)} /></LiveKitRoom></main>
  );
  return (
    <main className="wrap"><div className="join">
      <div><h1>Watch a call as it happens</h1><ul className="m"><li>Read the conversation live</li><li>See how fast Alex replies</li><li>{DEMO_MODE ? "Follow the booking and clinic lookups" : "Pause the AI and take control"}</li></ul></div>
      <form className="card" onSubmit={(e) => { e.preventDefault(); void connect(); }}><h2>Live monitor</h2><p className="m">Start a call first, then open the monitor.</p>{error && <p className="err" style={{ margin: 0 }}>{error}</p>}<button disabled={loading}>{loading ? "Connecting" : "Start monitoring"}</button></form>
    </div></main>
  );
}
