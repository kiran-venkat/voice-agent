"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import {
  LiveKitRoom,
  RoomAudioRenderer,
  useDataChannel,
  useRemoteParticipants,
} from "@livekit/components-react";
import {
  fetchToken,
  authHeaders,
  BackendError,
  BACKEND_URL,
  DEMO_MODE,
  ROOM_NAME,
  MONITOR_TOPIC,
  TURNSTILE_SITE_KEY,
  decodeMonitorEvent,
  type TranscriptEntry,
} from "../lib/livekit";
import { Turnstile } from "../lib/turnstile";
import Link from "next/link";

const DEMO_NOTICE = "Public demo — don't share real personal details. Calls are limited to 3 minutes and deleted after 24 hours.";
const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

const STATE: Record<string, string> = { listening: "Listening", thinking: "Thinking", speaking: "Speaking", idle: "Ready" };
const BARS = [0.35, 0.6, 0.9, 0.5, 1, 0.7, 0.95, 0.45, 0.65, 0.3];

// ── Call UI (must live inside <LiveKitRoom>) ──────────────────────────────────

function CallInterface({ participantName, maxCallSeconds }: { participantName: string; maxCallSeconds: number | null }) {
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [agentState, setAgentState] = useState("connecting");
  const [callStatus, setCallStatus] = useState("connected");
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const logRef = useRef<HTMLDivElement>(null);
  const agentJoined = useRemoteParticipants().some((p) => p.isAgent);
  const waiting = !agentJoined && agentState === "connecting";

  // The demo's time limit runs from when the agent joins (the agent enforces it).
  useEffect(() => { if (agentJoined && startedAt === null) setStartedAt(Date.now()); }, [agentJoined, startedAt]);
  useEffect(() => {
    if (!maxCallSeconds) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [maxCallSeconds]);
  const left = maxCallSeconds && startedAt !== null ? Math.max(0, maxCallSeconds - Math.floor((now - startedAt) / 1000)) : null;

  // Subscribe to monitoring events from the agent's data channel
  useDataChannel(MONITOR_TOPIC, (msg) => {
    const event = decodeMonitorEvent(msg.payload);
    if (!event) return;
    if (event.type === "transcript" && event.data.final !== false) {
      setTranscript((prev) => [...prev, { role: event.data.role as "user" | "agent", text: event.data.text as string, ts: event.ts }]);
    } else if (event.type === "agent_state") {
      setAgentState(event.data.state as string);
    } else if (event.type === "call_status") {
      setCallStatus(event.data.status as string);
    }
  });

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [transcript]);

  const paused = callStatus === "takeover_active";
  const person = callStatus === "transferring";
  const label = paused ? "Paused" : person ? "With a person" : STATE[agentState] ?? "Connecting";
  return (
    <>
      {/* Plays agent and other participant audio */}
      <RoomAudioRenderer />
      <div className="call">
        <div className="voice">
          <div className={`wave ${agentState === "speaking" && !paused && !person ? "" : "still"}`}>
            {BARS.map((h, i) => <i key={i} style={{ "--h": h, animationDelay: `${-i * 0.17}s` } as React.CSSProperties} />)}
          </div>
          <h1>{label}</h1>
          <p className="m">Alex, AI receptionist</p>
          {waiting && DEMO_MODE
            ? <p className="s m" role="status">Connecting the agent… (free hosting can take up to 20 s to wake)</p>
            : <p className="s m">Microphone on. Speak naturally.</p>}
          {left !== null && <p className="s m">Demo call ends in {clock(left)}</p>}
        </div>
        <div className="log" ref={logRef}>
          {!transcript.length && <p className="m">Your conversation will appear here.</p>}
          {transcript.map((t, i) => <div key={i} className={t.role === "user" ? "u" : "a"}><b>{t.role === "user" ? participantName : "Alex"}</b><p>{t.text}</p></div>)}
        </div>
      </div>
      <div className="try"><span style={{ border: 0, padding: 0 }} className="m">Try saying</span><span>Book an appointment</span><span>Check my appointment</span><span>Move it to another day</span>{!DEMO_MODE && <span>Talk to a person</span>}</div>
    </>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function CallPage() {
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [lkUrl, setLkUrl] = useState("");
  const [room, setRoom] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [maxCallSeconds, setMaxCallSeconds] = useState<number | null>(null);
  // Public demo: a fresh Turnstile token is needed for every call request.
  const [botToken, setBotToken] = useState<string | null>(null);
  const [botReset, setBotReset] = useState(0);
  const needsBotCheck = DEMO_MODE && !!TURNSTILE_SITE_KEY;

  const joinCall = useCallback(async () => {
    if (!name.trim() || (needsBotCheck && !botToken)) return;
    setLoading(true);
    setError("");
    try {
      // Unique room per call so each call is its own CallSession (per-call history).
      // In demo mode the backend ignores this and picks the room itself.
      const roomName = `${ROOM_NAME}-${Date.now()}`;
      const result = await fetchToken(name.trim(), "caller", roomName, botToken ?? undefined);
      setRoom(result.roomName);
      setMaxCallSeconds(result.maxCallSeconds);
      setToken(result.token);
      setLkUrl(result.livekitUrl);
    } catch (e) {
      // 403 bot check, 429 daily caps, 503 demo paused: the backend's message says what to do.
      setError(e instanceof BackendError && DEMO_MODE && [403, 429, 503].includes(e.status)
        ? e.message
        : DEMO_MODE ? "Could not reach the demo server. Please try again in a moment." : "Could not connect. Is the backend running on port 8000?");
    } finally {
      setLoading(false);
      if (needsBotCheck) setBotReset((n) => n + 1);
    }
  }, [name, botToken, needsBotCheck]);

  const leaveCall = useCallback(() => {
    // Close the call record right away; the agent adds the summary later.
    if (room) {
      fetch(`${BACKEND_URL}/api/calls/${encodeURIComponent(room)}/end`, {
        method: "POST",
        headers: authHeaders(),
        keepalive: true,
      }).catch(() => {});
    }
    setToken("");
    setLkUrl("");
  }, [room]);

  if (token && lkUrl) {
    return (
      <main className="wrap">
        <div className="card">
          <div className="bar"><span>Joined as <b>{name}</b></span>
            <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
              {DEMO_MODE && <Link className="s" href="/monitor" target="_blank" rel="noopener">Watch it live in the monitor</Link>}
              <button className="end" onClick={leaveCall}>Leave call</button>
            </span></div>
          <LiveKitRoom token={token} serverUrl={lkUrl} connect audio video={false} onDisconnected={leaveCall}>
            <CallInterface participantName={name} maxCallSeconds={maxCallSeconds} />
          </LiveKitRoom>
        </div>
        {DEMO_MODE && <p className="s m" style={{ marginTop: 12 }}>{DEMO_NOTICE}</p>}
      </main>
    );
  }

  return (
    <main className="wrap">
      <div className="join">
        <div><h1>Talk to Alex, your AI receptionist</h1>
          <ul className="m"><li>Book an appointment by voice</li><li>Look up, reschedule or cancel one</li>{DEMO_MODE ? <li>Ask about the clinic: hours, prices, insurance</li> : <li>Ask for a person and get transferred</li>}</ul>
          {DEMO_MODE && <p className="s m" role="note">{DEMO_NOTICE}</p>}</div>
        <form className="card" onSubmit={(e) => { e.preventDefault(); void joinCall(); }}>
          <label htmlFor="name"><h2>Your name</h2></label>
          <input id="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={40} autoComplete="given-name" />
          {needsBotCheck && <Turnstile siteKey={TURNSTILE_SITE_KEY} onToken={setBotToken} resetKey={botReset} />}
          {error && <p className="err" style={{ margin: 0 }}>{error}</p>}
          <button disabled={loading || !name.trim() || (needsBotCheck && !botToken)}>{loading ? "Connecting" : "Start call"}</button>
          <p className="s m">Your browser will ask to use the microphone.</p>
        </form>
      </div>
    </main>
  );
}
