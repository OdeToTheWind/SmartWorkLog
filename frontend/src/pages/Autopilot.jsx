import React, { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useWorkspace } from "../lib/workspace";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import ActionCard from "../components/ActionCard";
import { toast } from "sonner";
import { BrainIcon as Brain, ArrowClockwiseIcon as Refresh, WarningIcon as Warning, XIcon as X } from "@phosphor-icons/react";

const SEV = {
  high: "bg-red-100 text-red-700 dark:bg-red-950/50 dark:text-red-300",
  medium: "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300",
  low: "bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300",
};
const TYPE_LABEL = {
  sla_breach: "Critical SLA", overdue: "Overdue", stale_task: "Stalled", long_blocked: "Blocked",
  overload: "Overload", missed_updates: "Missed updates", burnout_risk: "Wellbeing",
};

export default function Autopilot() {
  const { user } = useAuth();
  const { plan, refreshPending } = useWorkspace();
  const canRun = ["supervisor", "hr", "super_admin"].includes(user.role) || plan === "solo";
  const [tab, setTab] = useState("open");
  const [insights, setInsights] = useState([]);
  const [actions, setActions] = useState([]);
  const [briefing, setBriefing] = useState(null);
  const [running, setRunning] = useState(false);

  const load = useCallback(async () => {
    try {
      const [ins, act, br] = await Promise.all([
        api.get("/autopilot/insights", { params: { status: tab } }),
        api.get("/ai/actions", { params: { status: "pending" } }),
        api.get("/autopilot/briefing"),
      ]);
      setInsights(ins.data); setActions(act.data); setBriefing(br.data);
    } catch (e) { toast.error(e?.response?.data?.detail || "Could not load autopilot"); }
  }, [tab]);
  useEffect(() => { load(); }, [load]);

  const run = async () => {
    setRunning(true);
    try {
      const { data } = await api.post("/autopilot/run");
      toast.success(data.skipped ? "Autopilot is turned off in Workspace settings" : `Scan complete: ${data.insights} risk(s), ${data.new_suggestions} new suggestion(s)`);
      await load(); refreshPending();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); } finally { setRunning(false); }
  };
  const dismiss = async (id) => {
    try { await api.post(`/autopilot/insights/${id}/dismiss`); load(); refreshPending(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  return (
    <div className="space-y-6 max-w-5xl" data-testid="autopilot-page">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-full bg-slate-900 dark:bg-zinc-100 flex items-center justify-center text-white dark:text-zinc-900"><Brain size={22} weight="fill" /></div>
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Ultron autopilot</h1>
            <div className="text-xs text-slate-500 dark:text-zinc-400">Watches for risks every hour and suggests fixes. Nothing happens without your approval.</div>
          </div>
        </div>
        {canRun && <Button onClick={run} disabled={running} data-testid="autopilot-run"><Refresh size={16} className={`mr-1 ${running ? "animate-spin" : ""}`} /> {running ? "Scanning…" : "Scan now"}</Button>}
      </div>

      {briefing && (
        <Card className="border-violet-200 dark:border-violet-900">
          <CardContent className="pt-6 text-sm leading-relaxed" data-testid="autopilot-briefing">{briefing.briefing}</CardContent>
        </Card>
      )}

      <Card>
        <CardHeader><CardTitle className="text-base">Waiting for your approval ({actions.length})</CardTitle></CardHeader>
        <CardContent className="space-y-2">
          {actions.length === 0 && <div className="text-sm text-slate-500 dark:text-zinc-400">No suggestions waiting.</div>}
          {actions.map((a) => <ActionCard key={a.id} action={a} onDecided={() => setTimeout(load, 300)} />)}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-base flex items-center gap-2"><Warning size={18} /> Risks</CardTitle>
          <div className="flex gap-1 text-xs">
            {["open", "resolved", "dismissed"].map((t) => (
              <button key={t} onClick={() => setTab(t)} className={`px-3 py-1 rounded-full border ${tab === t ? "bg-slate-900 text-white border-slate-900 dark:bg-zinc-100 dark:text-zinc-900" : "border-slate-200 dark:border-zinc-700"}`}>{t}</button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {insights.length === 0 && <div className="text-sm text-slate-500 dark:text-zinc-400">{tab === "open" ? "All clear 🎉" : "Nothing here."}</div>}
          {insights.map((i) => (
            <div key={i.id} className="flex items-start gap-3 border border-slate-200 dark:border-zinc-800 rounded-lg p-3" data-testid={`insight-${i.type}`}>
              <span className={`text-[11px] font-semibold uppercase px-2 py-0.5 rounded-full ${SEV[i.severity]}`}>{i.severity}</span>
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium">{i.title}</div>
                {i.detail && <div className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">{i.detail}</div>}
                <div className="text-[11px] text-slate-400 mt-1">{TYPE_LABEL[i.type] || i.type} · updated {new Date(i.updated_at).toLocaleString()}</div>
              </div>
              {tab === "open" && (
                <button onClick={() => dismiss(i.id)} title="Dismiss" className="text-slate-400 hover:text-slate-700 dark:hover:text-zinc-200"><X size={16} /></button>
              )}
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
