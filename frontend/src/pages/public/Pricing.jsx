import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import PublicLayout from "./PublicLayout";
import { api } from "../../lib/api";
import { SITE, salesHref } from "../../lib/site";
import { CheckIcon as Check } from "@phosphor-icons/react";

const FAQ = [
  ["Do I need a card for the trial?", "No. Pick a plan, use it free for the trial, then subscribe from Workspace → Billing. If you don't, the workspace turns read-only — nothing is deleted."],
  ["How are seats counted?", "By active people. You choose the seat count when you subscribe and can add seats any time; deactivated people don't count."],
  ["Is GST included?", "Indian prices are exclusive of 18% GST. Add your GSTIN in billing details to get a GST invoice for input credit."],
  ["Can we pay yearly?", "Yes — yearly billing costs 10 months, so two months are free."],
  ["Where is our data stored, and who owns it?", "You own it. It is encrypted in transit, export is always available, and we sign a data-processing agreement. Enterprise can choose a dedicated or on-premise install."],
  ["Do you help us get started?", "Yes. Our setup service imports your people, teams and leave rules and trains your managers in one day."],
];

export default function Pricing() {
  const [cat, setCat] = useState(null);
  const [cur, setCur] = useState("INR");
  const [yearly, setYearly] = useState(false);
  useEffect(() => { api.get("/public/plans").then((r) => setCat(r.data)).catch(() => {}); }, []);
  const fmt = (v) => (cur === "INR" ? `₹${v.toLocaleString("en-IN")}` : `$${v}`);

  return (
    <PublicLayout>
      <section className="max-w-6xl mx-auto px-4 py-14" data-testid="pricing">
        <h1 className="text-4xl font-bold tracking-tight text-center">Pricing</h1>
        <p className="text-center text-slate-600 dark:text-zinc-400 mt-2">{cat ? `${cat.trial_days}-day free trial on every paid plan.` : ""} Per active person, per month.</p>
        <div className="flex justify-center gap-3 mt-6 text-sm">
          <div className="inline-flex rounded-md border border-slate-300 dark:border-zinc-700 overflow-hidden">
            {["INR", "USD"].map((c) => <button key={c} onClick={() => setCur(c)} className={`px-3 py-1.5 ${cur === c ? "bg-slate-900 text-white dark:bg-zinc-50 dark:text-zinc-900" : ""}`}>{c === "INR" ? "₹ India" : "$ International"}</button>)}
          </div>
          <div className="inline-flex rounded-md border border-slate-300 dark:border-zinc-700 overflow-hidden">
            {[[false, "Monthly"], [true, "Yearly · 2 months free"]].map(([v, l]) => <button key={l} onClick={() => setYearly(v)} className={`px-3 py-1.5 ${yearly === v ? "bg-slate-900 text-white dark:bg-zinc-50 dark:text-zinc-900" : ""}`}>{l}</button>)}
          </div>
        </div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4 mt-10">
          {(cat?.plans || []).map((p) => {
            const price = cat.prices[p.key];
            const monthly = price ? price[cur].monthly : null;
            const shown = price ? (yearly ? price[cur].yearly / 12 : monthly) : null;
            const featured = p.key === "team";
            return (
              <div key={p.key} className={`rounded-2xl border p-6 flex flex-col ${featured ? "border-violet-500 ring-2 ring-violet-200 dark:ring-violet-900" : "border-slate-200 dark:border-zinc-800"}`} data-testid={`price-${p.key}`}>
                <div className="font-semibold text-lg">{p.label}</div>
                <div className="text-sm text-slate-500 dark:text-zinc-400">{p.tagline}</div>
                <div className="mt-4 min-h-[64px]">
                  {price === null ? <div className="text-2xl font-bold">Custom</div>
                    : monthly === 0 ? <div className="text-3xl font-bold">Free</div>
                    : <><span className="text-3xl font-bold">{fmt(Math.round(shown * 100) / 100)}</span><span className="text-sm text-slate-500"> / person / month</span>
                        {yearly && <div className="text-xs text-slate-500">billed {fmt(price[cur].yearly)} per person per year</div>}
                        {cur === "INR" && <div className="text-xs text-slate-500">+ GST</div>}</>}
                </div>
                <div className="text-sm mt-2">{p.max_users ? `Up to ${p.max_users} ${p.max_users === 1 ? "person" : "people"}` : "Unlimited people"} · {p.ai_daily ? `${p.ai_daily.toLocaleString()} AI requests/day` : "Unlimited AI"}</div>
                <ul className="mt-4 space-y-2 text-sm flex-1">
                  {p.features.map((f) => <li key={f} className="flex gap-2"><Check size={16} className="text-emerald-600 mt-0.5 flex-shrink-0" />{cat.feature_labels[f]}</li>)}
                </ul>
                {p.self_serve
                  ? <Link to={`/login?tab=register&plan=${p.key}`} className={`mt-6 text-center rounded-md px-4 py-2 font-medium ${featured ? "text-white ai-gradient" : "border border-slate-300 dark:border-zinc-700"}`}>{monthly === 0 ? "Start free" : "Start free trial"}</Link>
                  : <a href={salesHref()} className="mt-6 text-center rounded-md px-4 py-2 font-medium border border-slate-300 dark:border-zinc-700">Talk to us</a>}
              </div>
            );
          })}
        </div>

        <div id="contact" className="mt-14 grid md:grid-cols-2 gap-8">
          <div className="rounded-2xl border border-slate-200 dark:border-zinc-800 p-6">
            <h2 className="font-semibold text-lg">Setup & training</h2>
            <p className="text-sm text-slate-600 dark:text-zinc-400 mt-2">We import your people, teams and leave rules, connect Telegram, and train managers — live in one day. One-time {cur === "INR" ? "₹15,000–₹50,000" : "$300–$800"} depending on size.</p>
            <h2 className="font-semibold text-lg mt-6">Enterprise & white-label</h2>
            <p className="text-sm text-slate-600 dark:text-zinc-400 mt-2">Unlimited seats, retention policies, SSO, a dedicated or on-premise install, and branded editions for HR consultancies.</p>
            {SITE.salesEmail && <a href={salesHref()} className="inline-block mt-4 underline">{SITE.salesEmail}</a>}
          </div>
          <div>
            <h2 className="font-semibold text-lg">Questions</h2>
            <dl className="mt-3 space-y-4">
              {FAQ.map(([q, a]) => <div key={q}><dt className="font-medium text-sm">{q}</dt><dd className="text-sm text-slate-600 dark:text-zinc-400 mt-1">{a}</dd></div>)}
            </dl>
          </div>
        </div>
      </section>
    </PublicLayout>
  );
}
