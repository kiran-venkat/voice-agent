/**
 * LiveKit helpers — token fetching and data channel messaging.
 */

export const BACKEND_URL =
  process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

export const ROOM_NAME = "main-room";

// ── Public demo (NEXT_PUBLIC_DEMO_MODE=true; backend DEMO_MODE=true) ─────────────
// Callers pass a Cloudflare Turnstile check; the backend returns a demo session token that
// unlocks this visitor's own call on the read/watch endpoints (sent as X-Demo-Session).
export const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "true";
export const TURNSTILE_SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ?? "";

const SESSION_KEY = "voice-agent-demo-session";
const ADMIN_KEY = "voice-agent-admin";

// The monitor usually runs in a second tab, which doesn't share sessionStorage, so the
// token lives in localStorage. It is room-scoped and expires on the server after an hour.
function storage(): Storage | null {
  return typeof window === "undefined" ? null : window.localStorage;
}

/** Remember the demo session token returned with the caller's LiveKit token. */
export function saveDemoSession(token: string): void {
  storage()?.setItem(SESSION_KEY, token);
}

/** Admin: open any page once with #admin=<ADMIN_SECRET> (never sent in a URL to a server). */
function adminSecret(): string | null {
  const store = storage();
  if (!store) return null;
  const match = window.location.hash.match(/(?:^#|&)admin=([^&]+)/);
  if (match) {
    store.setItem(ADMIN_KEY, decodeURIComponent(match[1]));
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  return store.getItem(ADMIN_KEY);
}

/** True when this browser holds the demo admin secret. */
export function isDemoAdmin(): boolean {
  return DEMO_MODE && !!adminSecret();
}

/** True when the read endpoints will answer (always outside demo mode). */
export function hasDemoAccess(): boolean {
  return !DEMO_MODE || !!adminSecret() || !!storage()?.getItem(SESSION_KEY);
}

/** Headers that unlock the read/watch endpoints in demo mode ({} otherwise). */
export function authHeaders(): Record<string, string> {
  if (!DEMO_MODE) return {};
  const admin = adminSecret();
  if (admin) return { Authorization: `Bearer ${admin}` };
  const session = storage()?.getItem(SESSION_KEY);
  return session ? { "X-Demo-Session": session } : {};
}

/** A failed backend call, with the server's visitor-friendly message when it sent one. */
export class BackendError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function backendError(res: Response): Promise<BackendError> {
  let message = `HTTP ${res.status}`;
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") message = body.detail;
  } catch { /* not JSON */ }
  return new BackendError(res.status, message);
}
export const MONITOR_TOPIC = "agent-monitor";

export type ParticipantRole = "caller" | "watcher";

export interface TokenResult {
  token: string;
  livekitUrl: string;
  roomName: string;
  identity: string;
  maxCallSeconds: number | null;
}

/**
 * Fetch a LiveKit access token from the backend for the given role.
 * Throws if the backend is unreachable, or a BackendError for a non-2xx status.
 * In demo mode the backend picks the caller's room and returns a session token, saved here.
 */
export async function fetchToken(
  participantName: string,
  role: ParticipantRole,
  roomName: string = ROOM_NAME,
  turnstileToken?: string,
): Promise<TokenResult> {
  const res = await fetch(`${BACKEND_URL}/api/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      room_name: roomName,
      participant_name: participantName,
      role,
      ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
    }),
  });

  if (!res.ok) {
    throw await backendError(res);
  }

  const data = await res.json();
  if (data.demo_session) saveDemoSession(data.demo_session);
  return {
    token: data.token,
    livekitUrl: data.livekit_url,
    roomName: data.room_name,
    identity: data.identity,
    maxCallSeconds: data.max_call_seconds ?? null,
  };
}

// ── Monitoring event types (mirror backend services/monitoring.py) ────────────

export type MonitorEventType =
  | "transcript"
  | "agent_state"
  | "intent"
  | "booking_update"
  | "call_status"
  | "transfer_status"
  | "turn_metrics"
  | "knowledge_lookup";

export interface MonitorEvent {
  type: MonitorEventType;
  data: Record<string, unknown>;
  ts: string;
}

export interface TranscriptEntry {
  role: "user" | "agent";
  text: string;
  ts: string;
}

// ── Takeover control messages (sent watcher → agent) ──────────────────────────

export const TAKEOVER_REQUEST = { type: "TAKEOVER_REQUEST" };
export const TAKEOVER_END = { type: "TAKEOVER_END" };

/** Encode a JSON control message for publishing on the data channel. */
export function encodeControlMessage(message: object): Uint8Array {
  return new TextEncoder().encode(JSON.stringify(message));
}

/** Decode a received data channel payload into a MonitorEvent, or null if malformed. */
export function decodeMonitorEvent(payload: Uint8Array): MonitorEvent | null {
  try {
    return JSON.parse(new TextDecoder().decode(payload)) as MonitorEvent;
  } catch {
    return null;
  }
}
