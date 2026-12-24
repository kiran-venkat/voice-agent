"use client";
import { Fragment, useState } from "react";
import { DemoLocked, Dot, Summary, Tile, firstLine, length, usePoll, type CallSession } from "../../lib/ui";
import { CallLookups } from "../../lib/knowledge";

const secs = (c: CallSession) => (c.ended_at ? (new Date(c.ended_at).getTime() - new Date(c.started_at).getTime()) / 1000 : 0);

export default function CallsPage() {
  const { data, error, locked } = usePoll<CallSession>("/api/calls", 30000);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const calls = data ?? [];
  const ended = calls.filter((c) => c.ended_at);
  const rows = calls.filter((c) => `${c.room_name} ${c.status} ${c.summary ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const days = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(); d.setDate(d.getDate() - 6 + i);
    return { label: i === 6 ? "Today" : d.toLocaleDateString("en-US", { weekday: "short" }), n: calls.filter((c) => new Date(c.started_at).toDateString() === d.toDateString()).length };
  });
  const max = Math.max(1, ...days.map((d) => d.n));
  return (
    <main className="wrap">
      <div className="head"><div><h1>Call history</h1><p className="m">Every call and its summary. Updates every 30 seconds.</p></div>
        <input type="search" placeholder="Search calls" aria-label="Search calls" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      {locked && <DemoLocked what="calls" />}
      {error && <p className="err">Could not load calls. Is the backend running on port 8000?</p>}
      {data && <>
        <div className="kpi">
          <Tile label="Calls" value={calls.length} sub="most recent" />
          <Tile label="Average length" value={ended.length ? length(ended.reduce((a, c) => a + secs(c), 0) / ended.length) : "None"} sub="per call" />
          <Tile label="Longest call" value={ended.length ? length(Math.max(...ended.map(secs))) : "None"} sub="start to finish" />
          <Tile label="Summaries ready" value={`${calls.filter((c) => c.summary).length} of ${calls.length}`} sub="written by AI" />
        </div>
        <div className="card" style={{ marginBottom: 16 }}><div className="bar"><h2>Calls in the last 7 days</h2></div>
          <div className="chart" style={{ height: 150, paddingBottom: 14 }}>{days.map((d) => <div key={d.label}><span className="s">{d.n}</span><i style={{ height: `${(d.n / max) * 70}%`, minHeight: 3, background: d.label === "Today" ? "var(--blue)" : "var(--ink)" }} /><span className="s m">{d.label}</span></div>)}</div></div>
        <div className="card">
          {rows.map((c) => <Fragment key={c.id}>
            <button className="row" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
              <code>{c.room_name}</code><span>{c.status === "active" ? <Dot c="ok">Active</Dot> : <Dot c="mute">Ended</Dot>}</span>
              <span className="n">{c.ended_at ? length(secs(c)) : "Ongoing"}</span><span className="m">{firstLine(c.summary)}</span>
            </button>
            {open === c.id && <div className="open sum"><p className="s m" style={{ marginBottom: 8 }}>Started {new Date(c.started_at).toLocaleString()}</p>{c.summary ? <Summary text={c.summary} /> : <p>No summary for this call.</p>}<CallLookups room={c.room_name} /></div>}
          </Fragment>)}
          {!rows.length && <p className="pad m">{calls.length ? "No calls match your search." : "No calls yet."}</p>}
        </div></>}
    </main>
  );
}
