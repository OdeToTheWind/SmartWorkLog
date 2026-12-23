import React, { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { downloadFile, fmtMinutes } from "../lib/workspace";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";
import { toast } from "sonner";
import { CheckCircleIcon as CheckCircle, XCircleIcon as XCircle, DownloadSimpleIcon as Download } from "@phosphor-icons/react";

const NONE = "__none__";
const firstOfMonth = () => { const d = new Date(); return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1)).toISOString().slice(0, 10); };
const today = () => new Date().toISOString().slice(0, 10);
const money = (n, cur) => (n == null ? "–" : new Intl.NumberFormat(undefined, { style: "currency", currency: cur || "INR", maximumFractionDigits: 0 }).format(n));

/** Clients, projects, billable report and weekly timesheet approvals (roadmap 2.4). */
export default function Projects() {
  const { user } = useAuth();
  const [sheets, setSheets] = useState([]);
  const [clients, setClients] = useState([]);
  const [projects, setProjects] = useState([]);
  const [report, setReport] = useState(null);
  const [range, setRange] = useState({ start: firstOfMonth(), end: today() });
  const [client, setClient] = useState("");
  const [proj, setProj] = useState({ name: "", client_id: NONE, billable: true, hourly_rate: "", currency: "INR", budget_hours: "" });

  const load = useCallback(async () => {
    const [s, c, p] = await Promise.all([
      api.get("/timesheets", { params: { status: "submitted" } }), api.get("/clients"), api.get("/projects", { params: { include_inactive: true } }),
    ]);
    setSheets(s.data.filter((x) => x.user_id !== user.id));
    setClients(c.data);
    setProjects(p.data);
  }, [user.id]);
  const loadReport = useCallback(async () => {
    try { const { data } = await api.get("/projects/report", { params: range }); setReport(data); }
    catch (e) { toast.error(e?.response?.data?.detail || "Could not load report"); }
  }, [range]);
  useEffect(() => { load().catch(() => {}); }, [load]);
  useEffect(() => { loadReport(); }, [loadReport]);

  const decide = async (id, approved) => {
    const note = approved ? null : window.prompt("What should they fix? (shown to them)") || null;
    if (!approved && note === null) return;
    try { await api.post(`/timesheets/${id}/decide`, { approved, note }); toast.success(approved ? "Approved" : "Sent back"); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const addClient = async () => {
    try { await api.post("/clients", { name: client }); setClient(""); toast.success("Client added"); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const addProject = async () => {
    try {
      await api.post("/projects", {
        name: proj.name, client_id: proj.client_id === NONE ? null : proj.client_id, billable: proj.billable, currency: proj.currency,
        hourly_rate: proj.hourly_rate === "" ? null : Number(proj.hourly_rate), budget_hours: proj.budget_hours === "" ? null : Number(proj.budget_hours),
      });
      setProj({ ...proj, name: "", hourly_rate: "", budget_hours: "" }); toast.success("Project added"); load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const toggle = async (p) => {
    try { await api.patch(`/projects/${p.id}`, { active: !p.active }); load(); } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  return (
    <div className="space-y-6 max-w-5xl" data-testid="projects-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Projects & timesheets</h1>
        <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Approve weekly timesheets, keep clients and projects, and see billable hours. An approved week is locked.</p>
      </div>

      <Card data-testid="timesheet-approvals">
        <CardHeader><CardTitle className="text-base">Timesheets waiting for you ({sheets.length})</CardTitle></CardHeader>
        <CardContent className="space-y-2">
          {sheets.length === 0 && <p className="text-sm text-slate-500 dark:text-zinc-400">Nothing to approve.</p>}
          {sheets.map((s) => (
            <div key={s.id} className="flex flex-wrap items-center gap-3 border-t first:border-t-0 border-slate-100 dark:border-zinc-800 py-2 text-sm">
              <span className="font-medium w-40 truncate">{s.user_name}</span>
              <span className="text-slate-500 dark:text-zinc-400">Week of {s.week_start}</span>
              <span className="tabular-nums">{fmtMinutes(s.total_minutes)}{s.billable_minutes ? ` · ${fmtMinutes(s.billable_minutes)} billable` : ""}</span>
              {s.note && <span className="text-xs text-slate-500 dark:text-zinc-400 italic truncate max-w-[200px]">"{s.note}"</span>}
              <span className="flex-1" />
              <Button size="sm" onClick={() => decide(s.id, true)} data-testid={`ts-approve-${s.id}`}><CheckCircle size={14} className="mr-1" /> Approve</Button>
              <Button size="sm" variant="outline" onClick={() => decide(s.id, false)}><XCircle size={14} className="mr-1" /> Send back</Button>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card data-testid="project-report">
        <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-2 space-y-0">
          <CardTitle className="text-base">Billable report</CardTitle>
          <div className="flex items-end gap-2">
            <div><Label className="text-xs">From</Label><Input type="date" value={range.start} onChange={(e) => setRange({ ...range, start: e.target.value })} /></div>
            <div><Label className="text-xs">To</Label><Input type="date" value={range.end} onChange={(e) => setRange({ ...range, end: e.target.value })} /></div>
            <Button size="sm" variant="outline" onClick={() => downloadFile("/projects/report.csv", range, `projects-${range.start}-${range.end}.csv`).catch(() => toast.error("Export failed"))}><Download size={14} className="mr-1" /> CSV</Button>
          </div>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          {report && (
            <>
              <div className="flex flex-wrap gap-4 text-sm mb-3">
                <span><b>{report.total_hours}</b> h logged</span>
                <span><b>{report.billable_hours}</b> h billable</span>
                {Object.entries(report.amount_by_currency).map(([cur, n]) => <span key={cur}><b>{money(n, cur)}</b></span>)}
              </div>
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Client</th><th>Project</th><th className="text-right">Hours</th><th className="text-right">Billable</th><th className="text-right">Amount</th><th className="text-right">Budget</th></tr></thead>
                <tbody>
                  {report.rows.length === 0 && <tr><td colSpan={6} className="py-4 text-center text-slate-500 dark:text-zinc-400">No time in this range.</td></tr>}
                  {report.rows.map((r) => (
                    <tr key={r.project_id || "none"} className="border-t border-slate-100 dark:border-zinc-800">
                      <td className="py-2">{r.client || "–"}</td><td>{r.project}</td>
                      <td className="text-right tabular-nums">{r.hours}</td><td className="text-right tabular-nums">{r.billable_hours}</td>
                      <td className="text-right tabular-nums">{money(r.amount, r.currency)}</td>
                      <td className={`text-right tabular-nums ${r.budget_used_pct > 100 ? "text-red-600" : ""}`}>{r.budget_used_pct != null ? `${r.budget_used_pct}%` : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </CardContent>
      </Card>

      <div className="grid md:grid-cols-3 gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">Clients</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div className="flex gap-2"><Input value={client} onChange={(e) => setClient(e.target.value)} placeholder="Client name" data-testid="client-name" /><Button size="sm" onClick={addClient} disabled={!client.trim()}>Add</Button></div>
            {clients.map((c) => <div key={c.id} className="py-1 border-t border-slate-100 dark:border-zinc-800">{c.name}</div>)}
          </CardContent>
        </Card>
        <Card className="md:col-span-2">
          <CardHeader><CardTitle className="text-base">Projects</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="grid sm:grid-cols-6 gap-2 items-end">
              <div className="sm:col-span-2"><Label className="text-xs">Name</Label><Input value={proj.name} onChange={(e) => setProj({ ...proj, name: e.target.value })} data-testid="project-name" /></div>
              <div className="sm:col-span-2"><Label className="text-xs">Client</Label>
                <Select value={proj.client_id} onValueChange={(v) => setProj({ ...proj, client_id: v })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value={NONE}>Internal (no client)</SelectItem>{clients.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
                </Select></div>
              <div><Label className="text-xs">Rate / h</Label><Input type="number" min="0" value={proj.hourly_rate} onChange={(e) => setProj({ ...proj, hourly_rate: e.target.value })} /></div>
              <div><Label className="text-xs">Currency</Label>
                <Select value={proj.currency} onValueChange={(v) => setProj({ ...proj, currency: v })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>{["INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD"].map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
                </Select></div>
              <div><Label className="text-xs">Budget h</Label><Input type="number" min="0" value={proj.budget_hours} onChange={(e) => setProj({ ...proj, budget_hours: e.target.value })} /></div>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={proj.billable} onChange={(e) => setProj({ ...proj, billable: e.target.checked })} /> Billable</label>
              <Button size="sm" onClick={addProject} disabled={!proj.name.trim()} data-testid="project-add">Add project</Button>
            </div>
            {projects.map((p) => (
              <div key={p.id} className={`flex items-center gap-2 py-1 border-t border-slate-100 dark:border-zinc-800 ${p.active ? "" : "opacity-50"}`}>
                <span className="flex-1">{p.client_name ? `${p.client_name} · ` : ""}{p.name}</span>
                <span className="text-xs text-slate-500 dark:text-zinc-400">{p.billable ? `billable${p.hourly_rate ? ` · ${money(p.hourly_rate, p.currency)}/h` : ""}` : "non-billable"}</span>
                <button className="text-xs underline" onClick={() => toggle(p)}>{p.active ? "Close" : "Reopen"}</button>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
