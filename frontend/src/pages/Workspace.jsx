import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useWorkspace, downloadFile } from "../lib/workspace";
import BillingPanel from "../components/BillingPanel";
import PolicyEditor from "../components/PolicyEditor";
import { BrandingSettings, CustomizeSettings, SsoSettings } from "../components/AdminSettings";
import { salesHref } from "../lib/site";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Switch } from "../components/ui/switch";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { toast } from "sonner";
import { BuildingsIcon as Buildings, CheckIcon as Check, DownloadSimpleIcon as Download } from "@phosphor-icons/react";

function Meter({ label, used, limit }) {
  const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div>
      <div className="flex justify-between text-sm"><span>{label}</span><span className="tabular-nums text-slate-500 dark:text-zinc-400">{used} / {limit ?? "∞"}</span></div>
      <div className="h-2 rounded-full bg-slate-100 dark:bg-zinc-800 mt-1 overflow-hidden">
        <div className={`h-full ${pct > 85 ? "bg-red-500" : "bg-violet-500"}`} style={{ width: limit ? `${pct}%` : "4%" }} />
      </div>
    </div>
  );
}

export default function Workspace() {
  const { user } = useAuth();
  const { ws, billing, refresh } = useWorkspace();
  const [settings, setSettings] = useState(null);
  const [preselect, setPreselect] = useState(null);
  const billed = !!billing?.enabled;
  const [saving, setSaving] = useState(false);
  const isOwner = user.role === "super_admin";

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { if (ws) setSettings(ws.settings); }, [ws]);
  if (!ws || !settings) return <div className="text-sm text-slate-500">Loading…</div>;
  const features = ws.plan.features;

  const choosePlan = async (key) => {
    if (!isOwner) return;
    if (billed && key === "enterprise") { window.location.href = salesHref(); return; }
    if (billed && key !== "solo") { setPreselect(key); return; }
    try { await api.patch("/workspace/plan", { plan: key }); await refresh(); toast.success(`Switched to ${key}`); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const save = async () => {
    setSaving(true);
    try {
      const body = { auto_timer: settings.auto_timer, autopilot_enabled: settings.autopilot_enabled,
        workday_hours: Number(settings.workday_hours), overload_hours_week: Number(settings.overload_hours_week) };
      if (features.includes("data_retention")) {
        if (settings.retention_days) body.retention_days = Number(settings.retention_days); else body.clear_retention = true;
      }
      await api.patch("/workspace/settings", body);
      await refresh(); toast.success("Settings saved");
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); } finally { setSaving(false); }
  };

  return (
    <div className="space-y-6 max-w-5xl" data-testid="workspace-page">
      <div className="flex items-center gap-3">
        <Buildings size={28} />
        <div>
          <h1 className="text-3xl font-bold tracking-tight">{ws.company.name}</h1>
          <div className="text-sm text-slate-500 dark:text-zinc-400">{ws.plan.label} plan · {ws.plan.tagline}</div>
        </div>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-base">Usage</CardTitle></CardHeader>
        <CardContent className="grid sm:grid-cols-2 gap-6">
          <Meter label="Active people" used={ws.usage.active_users} limit={ws.plan.max_users} />
          <Meter label="AI requests today" used={ws.usage.ai_requests_today} limit={ws.plan.ai_daily} />
          {!ws.ai_enabled && <div className="sm:col-span-2 text-xs text-amber-600">No GEMINI_API_KEY configured on the server — Jarvis runs in basic (rule-based) mode.</div>}
        </CardContent>
      </Card>

      <div>
        <div className="label-eyebrow mb-2">Plans {isOwner ? "" : "(only the Super Admin can change the plan)"}</div>
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {ws.plans.map((p) => {
            const current = p.key === ws.plan.key;
            return (
              <div key={p.key} className={`rounded-xl border p-4 flex flex-col ${current ? "border-violet-500 ring-2 ring-violet-200 dark:ring-violet-900" : "border-slate-200 dark:border-zinc-800"} bg-white dark:bg-zinc-900`} data-testid={`plan-${p.key}`}>
                <div className="font-semibold">{p.label}</div>
                <div className="text-xs text-slate-500 dark:text-zinc-400">{p.tagline}</div>
                <div className="text-xs mt-2">{p.max_users ? `Up to ${p.max_users} ${p.max_users === 1 ? "person" : "people"}` : "Unlimited people"} · {p.ai_daily ? `${p.ai_daily} AI req/day` : "Unlimited AI"}</div>
                <ul className="mt-3 space-y-1 text-xs flex-1">
                  {p.features.map((f) => <li key={f} className="flex gap-1.5"><Check size={12} className="text-emerald-600 mt-0.5 flex-shrink-0" />{ws.feature_labels[f] || f}</li>)}
                </ul>
                {p.price && billed && <div className="text-sm font-semibold mt-2">{p.price.INR ? <>₹{p.price.INR}<span className="text-xs font-normal text-slate-500"> / user / month · ${p.price.USD} abroad</span></> : "Free"}</div>}
                {!p.price && billed && <div className="text-sm font-semibold mt-2">Custom pricing</div>}
                {isOwner && !current && <Button size="sm" variant="outline" className="mt-3" onClick={() => choosePlan(p.key)}>{billed ? (p.key === "enterprise" ? "Contact us" : p.key === "solo" ? "Switch to Solo" : `Subscribe to ${p.label}`) : `Switch to ${p.label}`}</Button>}
                {current && <div className="mt-3 text-xs font-medium text-violet-600">Current plan</div>}
              </div>
            );
          })}
        </div>
      </div>

      <BillingPanel preselect={preselect} onPreselectUsed={() => setPreselect(null)} />

      <Card>
        <CardHeader><CardTitle className="text-base">Automation & AI settings</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <div><Label>Auto-timer</Label><div className="text-xs text-slate-500 dark:text-zinc-400">Start a timer when someone moves their own task to In progress.</div></div>
            <Switch checked={!!settings.auto_timer} onCheckedChange={(v) => setSettings({ ...settings, auto_timer: v })} data-testid="set-auto-timer" />
          </div>
          <div className="flex items-center justify-between gap-4">
            <div><Label>Ultron autopilot</Label><div className="text-xs text-slate-500 dark:text-zinc-400">Hourly risk scan with suggested actions (always human-approved).</div></div>
            <Switch checked={!!settings.autopilot_enabled} onCheckedChange={(v) => setSettings({ ...settings, autopilot_enabled: v })} data-testid="set-autopilot" />
          </div>
          <div className="grid sm:grid-cols-3 gap-4">
            <div><Label className="text-xs">Workday (hours)</Label><Input type="number" min="1" max="16" value={settings.workday_hours} onChange={(e) => setSettings({ ...settings, workday_hours: e.target.value })} /></div>
            <div><Label className="text-xs">Overload threshold (h / 7 days)</Label><Input type="number" min="10" max="100" value={settings.overload_hours_week} onChange={(e) => setSettings({ ...settings, overload_hours_week: e.target.value })} /></div>
            <div>
              <Label className="text-xs">Data retention (days){!features.includes("data_retention") && " — Enterprise"}</Label>
              <Input type="number" min="30" placeholder="Keep forever" disabled={!features.includes("data_retention")} value={settings.retention_days || ""} onChange={(e) => setSettings({ ...settings, retention_days: e.target.value })} />
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button onClick={save} disabled={saving} data-testid="set-save">{saving ? "Saving…" : "Save settings"}</Button>
            {features.includes("audit_export") && (
              <Button variant="outline" onClick={() => downloadFile("/workspace/audit-export.csv", {}, "audit-log.csv").catch(() => toast.error("Export failed"))}>
                <Download size={14} className="mr-1" /> Export audit log
              </Button>
            )}
          </div>
        </CardContent>
      </Card>
      {ws?.company?.plan !== "solo" && <PolicyEditor />}
      <CustomizeSettings />
      {isOwner && ws?.company?.plan !== "solo" && <SsoSettings />}
      {isOwner && ws?.company?.plan !== "solo" && <BrandingSettings />}
    </div>
  );
}
