"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { BACKEND_URL, authHeaders, hasDemoAccess } from "./livekit";

export interface CallSession { id: string; room_name: string; status: string; summary: string | null; started_at: string; ended_at: string | null }

/** Coloured status dot with a label. `c` is a colour token from globals.css. */
export function Dot({ c, children }: { c: string; children: React.ReactNode }) {
  return <span className="dot" style={{ "--c": `var(--${c})` } as React.CSSProperties}>{children}</span>;
}

/** A key-number card. */
export function Tile({ label, value, sub }: { label: string; value: React.ReactNode; sub: string }) {
  return <div className="card"><span className="m">{label}</span><span className="big">{value}</span><span className="s m">{sub}</span></div>;
}

/** Fetch a backend list now and on an interval. In the public demo, `locked` means this
 * browser has no demo call yet, so the scoped endpoints aren't asked at all. */
export function usePoll<T>(path: string, ms: number) {
  const [data, setData] = useState<T[] | null>(null);
  const [error, setError] = useState(false);
  const [locked, setLocked] = useState(false);
  useEffect(() => {
    let live = true;
    const load = async () => {
      if (!hasDemoAccess()) { if (live) setLocked(true); return; }
      try {
        const res = await fetch(`${BACKEND_URL}${path}`, { headers: authHeaders() });
        if (res.status === 401) { if (live) setLocked(true); return; }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const rows = (await res.json()) as T[];
        if (live) { setData(rows); setError(false); setLocked(false); }
      } catch { if (live) setError(true); }
    };
    void load();
    const id = setInterval(load, ms);
    return () => { live = false; clearInterval(id); };
  }, [path, ms]);
  return { data, error, locked };
}

/** Shown in the public demo on pages that need the visitor's own call first. */
export function DemoLocked({ what }: { what: string }) {
  return <p className="m">In the public demo you can only see your own {what}. <Link href="/">Make a call</Link> first, then come back here.</p>;
}

const bold = (t: string) => t.split("**").map((p, i) => (i % 2 ? <b key={i}>{p}</b> : p));

/** Render the AI summary's simple markdown bullets. */
export function Summary({ text }: { text: string }) {
  const lines = text.split("\n").filter((l) => l.trim());
  return <ul>{lines.map((l, i) => <li key={i} style={/^\s+/.test(l) ? { marginLeft: 18 } : undefined}>{bold(l.trim().replace(/^([-*•]|\d+\.)\s+/, ""))}</li>)}</ul>;
}

export const firstLine = (t: string | null) => (t ? t.split("\n")[0].replace(/\*\*/g, "").replace(/^[-*•]\s+/, "") : "No summary");

export function length(secs: number): string {
  const s = Math.max(0, Math.round(secs));
  return s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`;
}

/** "2026-12-16" → "Dec 16, 2026"; other text is returned unchanged. */
export function niceDate(v: string): string {
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? `${v}T00:00` : v);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}
