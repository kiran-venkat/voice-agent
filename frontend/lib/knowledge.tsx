"use client";
/**
 * Knowledge lookups (RAG slice 8): the `knowledge_lookup` event, a reducer for the live
 * panel, and the cards shared by /monitor and /calls.
 *
 * `answerable` in the event means "passed the retrieval gate", NOT "answered": the AI
 * decides from the passages whether they contain the answer. Whether it actually
 * answered is in the transcript, so nothing here claims it did.
 */
import { useEffect, useState } from "react";
import { BACKEND_URL, authHeaders, type MonitorEvent } from "./livekit";
import { Dot } from "./ui";

export interface KnowledgeChunk {
  chunk_id: string; rank: number; score: number; doc_path: string; doc_title: string;
  heading_path: string; snippet: string; used: boolean; version?: number | null;
  /** "clinic" or "third_party" (slice 6 fix-up); absent on older rows. */
  authority?: string | null;
}

export interface KnowledgeLookup {
  lookup_id: string; question: string; answerable: boolean; top_score: number | null;
  threshold: number | null; mode: string | null; latency_ms: number | null;
  chunks: KnowledgeChunk[]; topic?: string | null;
  /** Event time (live) or created_at (stored row). */
  ts?: string; created_at?: string;
}

export const MAX_LIVE_LOOKUPS = 50;

/** Live panel state: newest first, one entry per lookup_id. Other event types are ignored. */
export function knowledgeReducer(state: KnowledgeLookup[], event: MonitorEvent): KnowledgeLookup[] {
  if (event.type !== "knowledge_lookup") return state;
  const d = event.data as Partial<KnowledgeLookup>;
  if (typeof d.lookup_id !== "string" || state.some((l) => l.lookup_id === d.lookup_id)) return state;
  const lookup: KnowledgeLookup = {
    lookup_id: d.lookup_id, question: String(d.question ?? ""), answerable: Boolean(d.answerable),
    top_score: d.top_score ?? null, threshold: d.threshold ?? null, mode: d.mode ?? null,
    latency_ms: d.latency_ms ?? null, topic: d.topic ?? null,
    chunks: Array.isArray(d.chunks) ? d.chunks : [], ts: event.ts,
  };
  return [lookup, ...state].slice(0, MAX_LIVE_LOOKUPS);
}

/** Fetch one call's stored lookups (oldest first) once. */
export function useCallLookups(room: string) {
  const [data, setData] = useState<KnowledgeLookup[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let live = true;
    fetch(`${BACKEND_URL}/api/calls/${encodeURIComponent(room)}/lookups`, { headers: authHeaders() })
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then((rows: KnowledgeLookup[]) => { if (live) setData(rows); })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [room]);
  return { data, error };
}

const score = (v: number | null | undefined) => (typeof v === "number" ? v.toFixed(2) : "–");
const ms = (v: number | null) => (typeof v === "number" ? `${v < 10 ? v.toFixed(1) : Math.round(v)} ms` : "–");
const time = (l: KnowledgeLookup) => { const t = l.ts ?? l.created_at; return t ? new Date(t).toLocaleTimeString("en-GB") : ""; };

/** "Passed gate" / "Below gate" with the top score against the threshold. */
export function GateBadge({ l }: { l: KnowledgeLookup }) {
  const cmp = l.top_score !== null && l.threshold !== null ? (l.top_score >= l.threshold ? "≥" : "<") : "vs";
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className="soon" style={{ color: `var(--${l.answerable ? "ok" : "warn"})`, borderColor: "currentColor" }}>
        <Dot c={l.answerable ? "ok" : "warn"}>{l.answerable ? "passed gate" : "below gate"}</Dot>
      </span>
      <span className="n" title="Top retrieval score against the retrieval gate threshold">top {score(l.top_score)} {cmp} gate {score(l.threshold)}</span>
    </span>
  );
}

/** One retrieved chunk; chunks passed to the AI are highlighted and numbered as citations. */
function ChunkRow({ c, cite }: { c: KnowledgeChunk; cite: number | null }) {
  const heading = c.heading_path || "Top of document";
  return (
    <li className={`grid gap-1 rounded-md border px-3 py-2 ${cite ? "border-[var(--blue)] bg-[color-mix(in_srgb,var(--blue)_7%,transparent)]" : "border-[var(--line)]"}`}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="n m">#{c.rank}</span>
        <b className="font-medium">{c.doc_title || c.doc_path}</b>
        <span className="s m">{heading}</span>
        {c.version != null && <span className="soon">v{c.version}</span>}
        {c.authority === "third_party" && <span className="soon" style={{ color: "var(--warn)", borderColor: "currentColor" }} title="From a third-party document, not clinic policy">third-party</span>}
        <span className="n ml-auto">{score(c.score)}</span>
        {cite && <span className="soon" style={{ color: "var(--blue)", borderColor: "currentColor" }} title="This passage was passed to the AI">cited [{cite}]</span>}
      </div>
      <p className="s m line-clamp-2 whitespace-pre-line">{c.snippet}</p>
      <code className="s m">{c.doc_path}</code>
    </li>
  );
}

/** One lookup: question, gate, score vs threshold, mode, latency and the retrieved chunks. */
export function LookupCard({ l }: { l: KnowledgeLookup }) {
  const chunks = [...l.chunks].sort((a, b) => a.rank - b.rank);
  let n = 0;
  const cites = chunks.map((c) => (c.used ? ++n : null));
  return (
    <article className="grid gap-3 border-t border-[var(--line)] px-5 py-4 first:border-t-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-medium">“{l.question}”</p>
        <span className="n m">{time(l)}</span>
      </div>
      <div className="s flex flex-wrap items-center gap-x-4 gap-y-1">
        <GateBadge l={l} />
        <span className="m">mode <span className="n" style={{ color: "var(--ink)" }}>{l.mode ?? "–"}</span></span>
        <span className="m">latency <span className="n" style={{ color: "var(--ink)" }}>{ms(l.latency_ms)}</span></span>
        {l.topic && <span className="m">topic <span style={{ color: "var(--ink)" }}>{l.topic}</span></span>}
      </div>
      {chunks.length ? <ol className="grid gap-2 p-0 list-none">{chunks.map((c, i) => <ChunkRow key={c.chunk_id ?? i} c={c} cite={cites[i]} />)}</ol>
        : <p className="s m">No passages were retrieved.</p>}
      {chunks.length > 0 && !n && <p className="s m">No passages were sent to the AI.</p>}
    </article>
  );
}

const NOTE = "“passed gate” means the passages went to the AI, not that it answered. The transcript shows what Alex said.";

/** The live "Knowledge" panel for /monitor (newest first). */
export function KnowledgePanel({ lookups, sub }: { lookups: KnowledgeLookup[]; sub?: string }) {
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="bar"><h2>Knowledge</h2><span className="s m">{sub ?? `${lookups.length} lookup${lookups.length === 1 ? "" : "s"}, newest first`}</span></div>
      {lookups.length ? <><p className="s m px-5 pt-3">{NOTE} Highlighted passages were given to the AI (citations).</p>{lookups.map((l) => <LookupCard key={l.lookup_id} l={l} />)}</>
        : <p className="pad m">Appears when Alex looks up clinic information.</p>}
    </div>
  );
}

/** A call's stored lookups, for the expanded row on /calls (in call order). */
export function CallLookups({ room }: { room: string }) {
  const { data, error } = useCallLookups(room);
  if (error) return <p className="s err" style={{ marginTop: 12 }}>Could not load knowledge lookups for this call.</p>;
  if (!data) return <p className="s m" style={{ marginTop: 12 }}>Loading knowledge lookups…</p>;
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div className="bar"><h2>Knowledge lookups</h2><span className="s m">{data.length ? `${data.length}, in call order` : "none"}</span></div>
      {data.length ? <><p className="s m px-5 pt-3">{NOTE}</p>{data.map((l) => <LookupCard key={l.lookup_id} l={l} />)}</>
        : <p className="pad m">Alex did not look up clinic information on this call.</p>}
    </div>
  );
}
