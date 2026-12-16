"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import {
  LiveKitRoom,
  RoomAudioRenderer,
  useDataChannel,
} from "@livekit/components-react";
import {
  fetchToken,
  BACKEND_URL,
  ROOM_NAME,
  MONITOR_TOPIC,
  decodeMonitorEvent,
  type TranscriptEntry,
} from "../lib/livekit";

const STATE: Record<string, string> = { listening: "Listening", thinking: "Thinking", speaking: "Speaking", idle: "Ready" };
const BARS = [0.35, 0.6, 0.9, 0.5, 1, 0.7, 0.95, 0.45, 0.65, 0.3];

// ── Call UI (must live inside <LiveKitRoom>) ──────────────────────────────────

function CallInterface({ participantName }: { participantName: string }) {
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [agentState, setAgentState] = useState("connecting");
  const [callStatus, setCallStatus] = useState("connected");
  const logRef = useRef<HTMLDivElement>(null);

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
          <p className="s m">Microphone on. Speak naturally.</p>
        </div>
        <div className="log" ref={logRef}>
          {!transcript.length && <p className="m">Your conversation will appear here.</p>}
          {transcript.map((t, i) => <div key={i} className={t.role === "user" ? "u" : "a"}><b>{t.role === "user" ? participantName : "Alex"}</b><p>{t.text}</p></div>)}
        </div>
      </div>
      <div className="try"><span style={{ border: 0, padding: 0 }} className="m">Try saying</span><span>Book an appointment</span><span>Check my appointment</span><span>Move it to another day</span><span>Talk to a person</span></div>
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

  const joinCall = useCallback(async () => {
    if (!name.trim()) return;
    setLoading(true);
    setError("");
    try {
      // Unique room per call so each call is its own CallSession (per-call history).
      const roomName = `${ROOM_NAME}-${Date.now()}`;
      const result = await fetchToken(name.trim(), "caller", roomName);
      setRoom(roomName);
      setToken(result.token);
      setLkUrl(result.livekitUrl);
    } catch {
      setError("Could not connect. Is the backend running on port 8000?");
    } finally {
      setLoading(false);
    }
  }, [name]);

  const leaveCall = useCallback(() => {
    // Close the call record right away; the agent adds the summary later.
    if (room) {
      fetch(`${BACKEND_URL}/api/calls/${encodeURIComponent(room)}/end`, {
        method: "POST",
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
          <div className="bar"><span>Joined as <b>{name}</b></span><button className="end" onClick={leaveCall}>Leave call</button></div>
          <LiveKitRoom token={token} serverUrl={lkUrl} connect audio video={false} onDisconnected={leaveCall}>
            <CallInterface participantName={name} />
          </LiveKitRoom>
        </div>
      </main>
    );
  }

  return (
    <main className="wrap">
      <div className="join">
        <div><h1>Talk to Alex, your AI receptionist</h1>
          <ul className="m"><li>Book an appointment by voice</li><li>Look up, reschedule or cancel one</li><li>Ask for a person and get transferred</li></ul></div>
        <form className="card" onSubmit={(e) => { e.preventDefault(); void joinCall(); }}>
          <label htmlFor="name"><h2>Your name</h2></label>
          <input id="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={40} autoComplete="given-name" />
          {error && <p className="err" style={{ margin: 0 }}>{error}</p>}
          <button disabled={loading || !name.trim()}>{loading ? "Connecting" : "Start call"}</button>
          <p className="s m">Your browser will ask to use the microphone.</p>
        </form>
      </div>
    </main>
  );
}
