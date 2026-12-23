import React, { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";
import { MODE_LABEL } from "./CheckInWidget";

const FIELDS = [
  { key: "workday_hours", label: "Workday (hours)", type: "number" },
  { key: "overload_hours_week", label: "Overload alert (hours / 7 days)", type: "number" },
  { key: "work_modes", label: "Allowed work modes", type: "modes" },
  { key: "location_at_checkin", label: "Location at check-in", type: "choice", options: { off: "Never ask", optional: "Ask (person decides)", required: "Required" } },
  { key: "weekly_off", label: "Weekly off days", type: "days" },
  { key: "holiday_region", label: "Holiday region / office", type: "text" },
  { key: "late_grace_minutes", label: "Late after shift start (minutes)", type: "number" },
  { key: "approver_ids", label: "Extra approvers (leave, timesheets)", type: "approvers" },
  { key: "timesheet_approval", label: "Weekly timesheet approval", type: "bool" },
  { key: "auto_timer", label: "Auto-start timer on In progress", type: "bool" },
  { key: "ai_monthly_allowance", label: "AI requests per month", type: "number" },
];
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

/** Per-team and per-person policy overrides (roadmap 2.1). Empty = inherit from the next level up. */
export default function PolicyEditor() {
  const [data, setData] = useState(null);
  const [users, setUsers] = useState([]);
  const [scope, setScope] = useState("");
  const [draft, setDraft] = useState({});
  const [effective, setEffective] = useState(null);

  const load = useCallback(async () => {
    const [p, u] = await Promise.all([api.get("/policies"), api.get("/users")]);
    setData(p.data);
    setUsers(u.data.filter((x) => x.active !== false));
  }, []);
  useEffect(() => { load().catch(() => {}); }, [load]);

  const target = useMemo(() => {
    if (!data || !scope) return null;
    const [kind, id] = scope.split(":");
    if (kind === "team") return { kind, id, current: data.teams.find((t) => t.id === id)?.policy || {} };
    return { kind: "user", id, current: users.find((x) => x.id === id)?.policy || {} };
  }, [data, scope, users]);

  useEffect(() => {
    setDraft(target ? { ...target.current } : {});
    setEffective(null);
    if (target?.kind === "user") api.get("/policies/effective", { params: { user_id: target.id } }).then(({ data: d }) => setEffective(d)).catch(() => {});
  }, [target]);

  if (!data) return null;
  const approvers = users.filter((x) => ["super_admin", "hr", "supervisor"].includes(x.role));
  const set = (k, v) => setDraft((d) => { const n = { ...d }; if (v === undefined || v === "" || (Array.isArray(v) && !v.length && k !== "weekly_off")) delete n[k]; else n[k] = v; return n; });
  const inherited = (k) => (effective ? `${JSON.stringify(effective.policy[k])} (${effective.source[k]})` : JSON.stringify((data.company[k] ?? data.defaults[k])));

  const save = async () => {
    const body = { clear: Object.keys(target.current).filter((k) => !(k in draft)) };
    FIELDS.forEach(({ key, type }) => { if (key in draft) body[key] = type === "number" ? Number(draft[key]) : draft[key]; });
    try {
      await api.patch(`/policies/${target.kind}/${target.id}`, body);
      toast.success("Policy saved");
      await load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  const toggleIn = (k, v) => { const cur = draft[k] || []; set(k, cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]); };

  return (
    <Card data-testid="policy-editor">
      <CardHeader>
        <CardTitle className="text-base">Team & person policies</CardTitle>
        <p className="text-sm text-slate-500 dark:text-zinc-400">Workspace settings apply to everyone. Override them for a team, or for one person (a person's setting wins over their team's). Leave a field empty to inherit.</p>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <select value={scope} onChange={(e) => setScope(e.target.value)} className="w-full sm:w-80 border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700" data-testid="policy-scope">
          <option value="">Choose a team or person…</option>
          <optgroup label="Teams">{data.teams.map((t) => <option key={t.id} value={`team:${t.id}`}>{t.name}{t.policy && Object.keys(t.policy).length ? " •" : ""}</option>)}</optgroup>
          <optgroup label="People">{users.map((x) => <option key={x.id} value={`user:${x.id}`}>{x.name}{x.policy && Object.keys(x.policy).length ? " •" : ""}</option>)}</optgroup>
        </select>
        {target && (
          <>
            <div className="grid md:grid-cols-2 gap-4">
              {FIELDS.map((f) => (
                <div key={f.key} className="space-y-1">
                  <Label className="text-xs">{f.label}</Label>
                  {f.type === "number" && <Input type="number" value={draft[f.key] ?? ""} placeholder={`inherit: ${inherited(f.key)}`} onChange={(e) => set(f.key, e.target.value)} data-testid={`policy-${f.key}`} />}
                  {f.type === "text" && <Input value={draft[f.key] ?? ""} placeholder={`inherit: ${inherited(f.key)}`} onChange={(e) => set(f.key, e.target.value)} />}
                  {f.type === "choice" && (
                    <select value={draft[f.key] ?? ""} onChange={(e) => set(f.key, e.target.value)} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
                      <option value="">Inherit ({inherited(f.key)})</option>
                      {Object.entries(f.options).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                  )}
                  {f.type === "bool" && (
                    <select value={f.key in draft ? String(draft[f.key]) : ""} onChange={(e) => set(f.key, e.target.value === "" ? undefined : e.target.value === "true")} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
                      <option value="">Inherit ({inherited(f.key)})</option><option value="true">On</option><option value="false">Off</option>
                    </select>
                  )}
                  {(f.type === "modes" || f.type === "days" || f.type === "approvers") && (
                    <div className="flex flex-wrap gap-2 text-xs">
                      {(f.type === "modes" ? data.work_modes.map((m) => [m, MODE_LABEL[m]]) : f.type === "days" ? DAYS.map((d) => [d, d]) : approvers.map((a) => [a.id, a.name])).map(([v, l]) => (
                        <label key={v} className="flex items-center gap-1 border rounded px-2 py-1 dark:border-zinc-700">
                          <input type="checkbox" checked={(draft[f.key] || []).includes(v)} onChange={() => toggleIn(f.key, v)} /> {l}
                        </label>
                      ))}
                      {f.key in draft ? <button className="underline" onClick={() => set(f.key, undefined)}>inherit</button> : <span className="text-slate-400">inheriting {inherited(f.key)}</span>}
                    </div>
                  )}
                </div>
              ))}
            </div>
            <div className="flex gap-2"><Button onClick={save} data-testid="policy-save">Save policy</Button><Button variant="ghost" onClick={() => setDraft({})}>Clear all overrides</Button></div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
