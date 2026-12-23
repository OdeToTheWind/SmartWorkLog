import React from "react";
import { Link } from "react-router-dom";
import PublicLayout from "./PublicLayout";
import { SITE } from "../../lib/site";
import {
  RobotIcon as Robot, TimerIcon as Timer, BrainIcon as Brain, TelegramLogoIcon as Telegram,
  ShieldCheckIcon as Shield, UsersThreeIcon as Users, CheckCircleIcon as CheckCircle,
} from "@phosphor-icons/react";

const FEATURES = [
  [Robot, "Jarvis, your AI chief-of-staff", "Ask “what's blocking the team?” or “log 2h on the invoice export”. Jarvis answers from live data and proposes changes — nothing happens until a person approves."],
  [Timer, "Work logs that write themselves", "One-click timers start when a task moves to In progress. At day's end, the AI drafts your update from what you actually did. Weekly timesheets export to CSV."],
  [Brain, "Autopilot that spots trouble early", "Hourly scans flag overdue critical work, stale tasks, blocked people, overload and burnout risk — each with a suggested fix for a manager to approve."],
  [Telegram, "Works where your team already is", "Post updates, log time, create tasks and approve actions from Telegram. Seven languages, right-to-left included."],
  [Users, "From one person to 250+", "Start solo for free. Add teams, supervisors, leave approvals and bulk import as you grow; Enterprise adds retention policies and compliance controls."],
  [Shield, "Built for DPDP-era trust", "Role-based access, full audit trail, right-to-delete, data-processing agreement and an employee data notice ready to share."],
];

export default function Landing() {
  return (
    <PublicLayout>
      <section className="max-w-6xl mx-auto px-4 pt-16 pb-12 text-center" data-testid="landing">
        <div className="inline-block text-xs font-medium rounded-full px-3 py-1 bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-200 mb-5">Daily updates · Time · Leave · AI that asks first</div>
        <h1 className="text-4xl sm:text-6xl font-bold tracking-tight max-w-4xl mx-auto">Know what your team did today — without chasing anyone.</h1>
        <p className="text-lg text-slate-600 dark:text-zinc-400 max-w-2xl mx-auto mt-5">
          {SITE.product} turns quick daily updates into tasks, timesheets and early warnings. An AI assistant does the busywork; your people stay in control.
        </p>
        <div className="flex flex-wrap justify-center gap-3 mt-8">
          <Link to="/login?tab=register" className="rounded-md px-5 py-3 font-medium text-white ai-gradient" data-testid="cta-trial">Start free trial</Link>
          <Link to="/demo" className="rounded-md px-5 py-3 font-medium border border-slate-300 dark:border-zinc-700" data-testid="cta-demo">Try the live demo</Link>
        </div>
        <div className="text-xs text-slate-500 dark:text-zinc-500 mt-3">No card needed · Solo is free forever</div>
      </section>

      {SITE.demoVideoUrl && (
        <section className="max-w-4xl mx-auto px-4 pb-12">
          <div className="aspect-video rounded-xl overflow-hidden border border-slate-200 dark:border-zinc-800 shadow-sm">
            <iframe title="2-minute product tour" src={SITE.demoVideoUrl} className="w-full h-full" allow="encrypted-media; picture-in-picture" allowFullScreen />
          </div>
        </section>
      )}

      <section className="max-w-6xl mx-auto px-4 py-12 grid sm:grid-cols-2 lg:grid-cols-3 gap-6">
        {FEATURES.map(([Icon, title, text]) => (
          <div key={title} className="rounded-xl border border-slate-200 dark:border-zinc-800 p-6">
            <Icon size={28} className="text-violet-600" />
            <h3 className="font-semibold mt-3">{title}</h3>
            <p className="text-sm text-slate-600 dark:text-zinc-400 mt-2">{text}</p>
          </div>
        ))}
      </section>

      <section className="bg-slate-50 dark:bg-zinc-900 border-y border-slate-200 dark:border-zinc-800">
        <div className="max-w-6xl mx-auto px-4 py-14 grid lg:grid-cols-2 gap-10 items-center">
          <div>
            <h2 className="text-3xl font-bold tracking-tight">AI that suggests. People who decide.</h2>
            <p className="text-slate-600 dark:text-zinc-400 mt-3">Every change Jarvis or the autopilot wants to make — a new task, a reassignment, a time entry — waits for someone with the right permissions to approve it. Then it runs with that person's own access, and the audit log records who said yes.</p>
          </div>
          <ul className="space-y-3">
            {["Read-only by default for AI — proposals expire after 7 days", "Employees see their own data; managers see their team; no public rankings", "Works without AI too: turn it off and everything else keeps running", "Your data stays yours — export any time, delete on request"].map((t) => (
              <li key={t} className="flex gap-2 text-sm"><CheckCircle size={20} className="text-emerald-600 flex-shrink-0" />{t}</li>
            ))}
          </ul>
        </div>
      </section>

      <section className="max-w-6xl mx-auto px-4 py-16 text-center">
        <h2 className="text-3xl font-bold tracking-tight">Simple per-person pricing</h2>
        <p className="text-slate-600 dark:text-zinc-400 mt-2">Solo free · Team from ₹149 ($3) per person per month · Business ₹249 ($5)</p>
        <Link to="/pricing" className="inline-block mt-6 rounded-md px-5 py-3 font-medium border border-slate-300 dark:border-zinc-700">See plans</Link>
      </section>
    </PublicLayout>
  );
}
