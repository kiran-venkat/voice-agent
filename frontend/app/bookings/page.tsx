"use client";
import { useState } from "react";
import { DemoLocked, Dot, Tile, niceDate, usePoll } from "../../lib/ui";

interface Appointment { id: string; confirmation_number: string; name: string; reason: string; date: string; time_slot: string; phone: string; status: string }

/** Local start time of an appointment, e.g. 2026-12-16 + "3:00 PM". */
function when(a: Appointment): Date {
  const d = new Date(`${a.date}T00:00`);
  const m = a.time_slot.match(/(\d+):(\d+)\s*([AP])/i);
  if (m) d.setHours((+m[1] % 12) + (m[3].toUpperCase() === "P" ? 12 : 0), +m[2]);
  return d;
}
const COLOR: Record<string, string> = { confirmed: "ok", cancelled: "red", completed: "blue" };
const day = (d: Date) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });

export default function BookingsPage() {
  const { data, error, locked } = usePoll<Appointment>("/api/appointments", 30000);
  const [q, setQ] = useState("");
  const all = data ?? [];
  const now = new Date();
  const next = all.filter((a) => a.status === "confirmed" && when(a) > now).sort((a, b) => +when(a) - +when(b))[0];
  // Show this week, or next week when today is a weekend.
  const mon = new Date(); mon.setHours(0, 0, 0, 0);
  const wd = mon.getDay(); mon.setDate(mon.getDate() + (wd === 0 ? 1 : wd === 6 ? 2 : 1 - wd));
  const week = Array.from({ length: 5 }, (_, i) => { const d = new Date(mon); d.setDate(d.getDate() + i); return d; });
  const rows = all.filter((a) => Object.values(a).join(" ").toLowerCase().includes(q.toLowerCase()));
  return (
    <main className="wrap">
      <div className="head"><div><h1>Bookings</h1><p className="m">Appointments booked by Alex. Updates every 30 seconds.</p></div>
        <input type="search" placeholder="Search bookings" aria-label="Search bookings" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      {locked && <DemoLocked what="bookings" />}
      {error && <p className="err">Could not load bookings. Is the backend running on port 8000?</p>}
      {data && <>
        <div className="kpi">
          <Tile label="Bookings" value={all.length} sub="most recent" />
          <Tile label="Confirmed" value={all.filter((a) => a.status === "confirmed").length} sub="appointments" />
          <Tile label="Cancelled" value={all.filter((a) => a.status === "cancelled").length} sub="appointments" />
          <Tile label="Next appointment" value={next ? day(when(next)) : "None"} sub={next ? `${next.time_slot}, ${next.name}` : "nothing coming up"} />
        </div>
        <div className="card" style={{ marginBottom: 16 }}><div className="bar"><h2>{day(week[0])} to {day(week[4])}</h2><span className="s m">Open Monday to Friday, 9 AM to 5 PM</span></div>
          <div className="week">{week.map((d) => {
            const list = all.filter((a) => when(a).toDateString() === d.toDateString()).sort((a, b) => +when(a) - +when(b));
            return <div key={+d}><span className="m">{d.toLocaleDateString("en-US", { weekday: "short" })} {d.getDate()}</span>{list.map((a) => <div key={a.id} className={`ev ${a.status === "cancelled" ? "x" : ""}`}><b>{a.time_slot}</b>{a.name}</div>)}{!list.length && <span className="s m">No bookings</span>}</div>;
          })}</div></div>
        <div className="card"><table className="stack"><thead><tr><th>Name</th><th>Date and time</th><th>Phone</th><th>Confirmation</th><th>Status</th></tr></thead><tbody>
          {rows.map((a) => <tr key={a.id}><td><div className="who"><span className="av">{a.name[0]?.toUpperCase()}</span><span>{a.name}<br /><span className="s m">{a.reason}</span></span></div></td><td>{niceDate(a.date)}<br /><span className="s m">{a.time_slot}</span></td><td className="n">{a.phone}</td><td><code>{a.confirmation_number}</code></td><td><Dot c={COLOR[a.status] ?? "mute"}>{a.status[0].toUpperCase() + a.status.slice(1)}</Dot></td></tr>)}
          {!rows.length && <tr><td colSpan={5} className="m">{all.length ? "No bookings match your search." : "No bookings yet."}</td></tr>}
        </tbody></table></div></>}
    </main>
  );
}
