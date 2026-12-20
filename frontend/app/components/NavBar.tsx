"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Dot, usePoll, type CallSession } from "../../lib/ui";

const LINKS = [["/", "Make a call"], ["/monitor", "Monitor"], ["/calls", "Call history"], ["/bookings", "Bookings"], ["/knowledge", "Knowledge"], ["/soon", "Coming soon"]];

export default function NavBar() {
  const path = usePathname();
  const { data } = usePoll<CallSession>("/api/calls", 5000);
  const active = data?.some((c) => c.status === "active");
  return (
    <div className="top"><div className="wrap">
      <div className="brand">
        <Link href="/"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6M8 5v14M13 8v8M18 3v18" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" /></svg>Voice Agent</Link>
        {data && <span className="s">{active ? <Dot c="ok">Call in progress</Dot> : <Dot c="mute">No active call</Dot>}</span>}
      </div>
      <nav>{LINKS.map(([href, label]) => <Link key={href} href={href} aria-current={path === href ? "page" : undefined}>{label}</Link>)}</nav>
    </div></div>
  );
}
