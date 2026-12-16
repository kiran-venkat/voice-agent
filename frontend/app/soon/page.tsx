const PLAN = [
  ["Speak to the caller", "Take over and talk to the caller directly. Today, taking over only pauses the AI.", "Some calls need a person straight away."],
  ["Watch several calls", "See every live call on one screen.", "One supervisor can look after a whole team's calls."],
  ["Call recordings", "Listen to a call again from Call history.", "Useful for training and for settling disputes."],
  ["Indian languages", "Talk to Alex in Hindi, Tamil and more.", "Callers are more comfortable in their own language."],
];

export default function SoonPage() {
  return (
    <main className="wrap">
      <div className="head"><div><h1>Coming soon</h1><p className="m">Planned features. None of these work yet.</p></div></div>
      <div className="card plan">{PLAN.map(([t, what, why]) => <article key={t}><h2>{t}<span className="soon">Coming soon</span></h2><p>{what}</p><p className="m">Why it matters: {why}</p></article>)}</div>
    </main>
  );
}
