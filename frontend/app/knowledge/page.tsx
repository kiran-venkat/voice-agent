"use client";
import { useEffect, useState } from "react";
import { BACKEND_URL } from "../../lib/livekit";
import { Dot, Tile, niceDate } from "../../lib/ui";

interface KnowledgeDoc {
  path: string; title: string; topic: string; version: number; effective_date: string | null;
  active: boolean; chunk_count: number; quarantined_count: number; quarantined_chunk_indexes: number[];
}
interface DocsResponse { strategy: string; documents: KnowledgeDoc[] }

export default function KnowledgePage() {
  const [data, setData] = useState<DocsResponse | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let live = true;
    fetch(`${BACKEND_URL}/api/knowledge/docs`)
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then((d: DocsResponse) => { if (live) setData(d); })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, []);

  const docs = data?.documents ?? [];
  const active = docs.filter((d) => d.active);
  const quarantined = docs.reduce((a, d) => a + d.quarantined_count, 0);
  return (
    <main className="wrap">
      <div className="head"><div><h1>Knowledge</h1><p className="m">The clinic documents Alex answers from, and any passages held back by the injection scan.</p></div></div>
      {error && <p className="err">Could not load the knowledge base. Is the backend running on port 8000?</p>}
      {data && <>
        <div className="kpi">
          <Tile label="Documents" value={`${active.length} of ${docs.length}`} sub="active" />
          <Tile label="Passages" value={active.reduce((a, d) => a + d.chunk_count, 0)} sub={`in active documents (${data.strategy})`} />
          <Tile label="Quarantined" value={quarantined} sub="passages held back by the injection scan" />
          <Tile label="Inactive" value={docs.length - active.length} sub="removed or superseded" />
        </div>
        <div className="card">
          <div className="bar"><h2>Documents</h2><span className="s m">Chunking strategy <code>{data.strategy}</code></span></div>
          {docs.length ? <table className="stack"><thead><tr><th>Document</th><th>Topic</th><th>Version</th><th>Effective</th><th>Status</th><th>Passages</th><th>Quarantined</th></tr></thead>
            <tbody>{docs.map((d) => <tr key={d.path} className={d.active ? "" : "m"}>
              <td><b className="font-medium">{d.title}</b><br /><code className="m">{d.path}</code></td>
              <td>{d.topic}</td>
              <td className="n">v{d.version}</td>
              <td>{d.effective_date ? niceDate(d.effective_date) : "–"}</td>
              <td>{d.active ? <Dot c="ok">Active</Dot> : <Dot c="mute">Inactive</Dot>}</td>
              <td className="n">{d.chunk_count}</td>
              <td>{d.quarantined_count ? <span style={{ color: "var(--red)" }}><span className="n">{d.quarantined_count}</span> <span className="s">(chunk {d.quarantined_chunk_indexes.map((i) => `#${i}`).join(", ")})</span></span> : <span className="n m">0</span>}</td>
            </tr>)}</tbody></table>
            : <p className="pad m">No documents ingested yet.</p>}
        </div></>}
    </main>
  );
}
