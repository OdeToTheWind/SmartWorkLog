import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { downloadFile } from "../lib/workspace";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");

/** White-label partner console (roadmap 4.2): client workspaces, their usage, new clients. */
export default function Partner() {
  const [data, setData] = useState(null);
  const [f, setF] = useState({ company_name: "", admin_name: "", admin_email: "", plan: "team" });
  const [made, setMade] = useState(null);
  const load = useCallback(() => api.get("/partner").then(({ data: d }) => setData(d)).catch(err), []);
  useEffect(() => { load(); }, [load]);
  const create = async () => {
    try { const { data: d } = await api.post("/partner/clients", f); setMade(d); setF({ company_name: "", admin_name: "", admin_email: "", plan: "team" }); load(); }
    catch (e) { err(e); }
  };
  if (!data) return null;
  return (
    <div className="space-y-6 max-w-5xl" data-testid="partner-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Clients</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Workspaces you run for your clients, under {data.partner.brand?.name || data.partner.name}. You see usage, never their people's data.</p>
        </div>
        <Button variant="outline" onClick={() => downloadFile("/partner/usage.csv", {}, "partner_usage.csv").catch(err)}>Usage CSV</Button>
      </div>
      <div className="grid grid-cols-2 gap-3 max-w-md">
        <div className="rounded-lg border border-slate-200 dark:border-zinc-800 p-4"><div className="text-xs text-slate-500 dark:text-zinc-400">Clients</div><div className="text-3xl font-semibold tabular-nums">{data.clients.length}{data.partner.max_clients ? <span className="text-base text-slate-500"> / {data.partner.max_clients}</span> : null}</div></div>
        <div className="rounded-lg border border-slate-200 dark:border-zinc-800 p-4"><div className="text-xs text-slate-500 dark:text-zinc-400">Active people</div><div className="text-3xl font-semibold tabular-nums">{data.total_active_people}</div></div>
      </div>
      <Card>
        <CardContent className="pt-6 overflow-x-auto">
          <table className="w-full text-sm" data-testid="partner-clients">
            <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Client</th><th>Plan</th><th className="text-right pr-6">Active people</th><th className="pr-4">Since</th><th className="pr-4">Last activity</th><th>Billing</th></tr></thead>
            <tbody>{data.clients.map((c) => (
              <tr key={c.id} className="border-t border-slate-100 dark:border-zinc-800"><td className="py-2">{c.name}</td><td>{c.plan}</td><td className="text-right tabular-nums pr-6">{c.active_people}</td>
                <td className="pr-4">{(c.created_at || "").slice(0, 10)}</td><td className="pr-4">{c.last_activity || "–"}</td><td>{c.billing_status || "–"}</td></tr>))}
            </tbody>
          </table>
          {data.clients.length === 0 && <p className="text-sm text-slate-500 dark:text-zinc-400">No clients yet.</p>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">New client workspace</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-sm">
          <div className="grid sm:grid-cols-4 gap-2 items-end">
            <div><Label className="text-xs">Company</Label><Input value={f.company_name} onChange={(e) => setF({ ...f, company_name: e.target.value })} data-testid="client-company" /></div>
            <div><Label className="text-xs">Their admin's name</Label><Input value={f.admin_name} onChange={(e) => setF({ ...f, admin_name: e.target.value })} data-testid="client-admin" /></div>
            <div><Label className="text-xs">Admin email</Label><Input type="email" value={f.admin_email} onChange={(e) => setF({ ...f, admin_email: e.target.value })} data-testid="client-email" /></div>
            <div><Label className="text-xs">Plan</Label>
              <select value={f.plan} onChange={(e) => setF({ ...f, plan: e.target.value })} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
                {["team", "business", "enterprise"].map((p) => <option key={p} value={p}>{p}</option>)}
              </select></div>
          </div>
          <Button size="sm" onClick={create} disabled={!f.company_name.trim() || !f.admin_name.trim() || !f.admin_email.includes("@")} data-testid="client-create">Create workspace</Button>
          {made && (
            <div className="rounded-md border border-slate-300 dark:border-zinc-700 p-3 space-y-1" data-testid="client-created">
              <div>Created. Temporary password for <b>{made.admin_email}</b>:</div>
              <div className="font-mono text-lg select-all">{made.temporary_password}</div>
              <div className="text-xs text-slate-500 dark:text-zinc-400">{made.note}</div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
