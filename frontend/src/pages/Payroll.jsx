import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { downloadFile } from "../lib/workspace";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { DownloadSimpleIcon as Download, LockSimpleIcon as Lock } from "@phosphor-icons/react";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");
const lastMonth = () => { const d = new Date(); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() - 1); return d.toISOString().slice(0, 7); };
const COLS = [["working_days", "Working"], ["present_days", "Present"], ["paid_leave_days", "Paid leave"], ["unpaid_leave_days", "Unpaid leave"],
  ["absent_days", "Absent"], ["lop_days", "LOP"], ["paid_days", "Paid days"], ["overtime_hours", "OT h"], ["shifts", "Shifts"]];

/** Payroll inputs per month and exports for Tally, Keka, greytHR (roadmap 4.4). */
export default function Payroll() {
  const { user } = useAuth();
  const [month, setMonth] = useState(lastMonth());
  const [data, setData] = useState(null);
  const load = useCallback(() => { setData(null); api.get(`/payroll/${month}`).then(({ data: d }) => setData(d)).catch(err); }, [month]);
  useEffect(() => { load(); }, [load]);

  const finalise = async () => {
    if (!window.confirm(`Freeze ${month}? Exports will use these numbers until it's reopened.`)) return;
    try { await api.post(`/payroll/${month}/finalise`); toast.success("Month finalised"); load(); } catch (e) { err(e); }
  };
  const reopen = async () => { try { await api.post(`/payroll/${month}/reopen`); load(); } catch (e) { err(e); } };
  const exp = async (fmt) => {
    try { await downloadFile(`/payroll/${month}/export`, { fmt }, `payroll_${fmt}_${month}.${fmt === "tally" ? "xml" : "csv"}`); }
    catch (e) {  // the error body arrives as a Blob because the request asked for a file
      try { toast.error(JSON.parse(await e.response.data.text()).detail); } catch { err(e); }
    }
  };
  const codes = async (file) => {
    if (!file) return;
    try { const { data: r } = await api.put("/payroll/codes", { csv: await file.text() }); toast.success(`Updated ${r.updated} code(s)`); r.errors.slice(0, 3).forEach((x) => toast.error(x.error)); load(); }
    catch (e) { err(e); }
  };

  return (
    <div className="space-y-6" data-testid="payroll-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Payroll</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Attendance, leave, loss-of-pay and overtime per person, ready for your payroll software.</p>
        </div>
        <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} className="border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700" data-testid="payroll-month" />
      </div>
      {data && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {data.final ? <span className="inline-flex items-center gap-1 font-medium" data-testid="payroll-final"><Lock size={16} /> Final since {data.finalised_at?.slice(0, 10)}</span>
              : <span className="text-slate-500 dark:text-zinc-400">Draft — numbers update as records change</span>}
            <div className="flex-1" />
            {data.final ? (user.role === "super_admin" && <Button size="sm" variant="outline" onClick={reopen}>Reopen</Button>)
              : <Button size="sm" onClick={finalise} data-testid="payroll-finalise">Finalise month</Button>}
            {["csv", "keka", "greythr", "tally"].map((f) => (
              <Button key={f} size="sm" variant="outline" onClick={() => exp(f)} data-testid={`payroll-export-${f}`}><Download size={14} className="mr-1" />{{ csv: "CSV", keka: "Keka", greythr: "greytHR", tally: "Tally XML" }[f]}</Button>
            ))}
          </div>
          {data.changed_since_final.length > 0 && <p className="text-sm rounded-md border border-slate-300 dark:border-zinc-700 px-3 py-2" data-testid="payroll-changed">Changed since finalising: {data.changed_since_final.join(", ")}. Reopen and finalise again to include the changes.</p>}
          {data.missing_codes.length > 0 && (
            <p className="text-sm text-slate-600 dark:text-zinc-300">
              {data.missing_codes.length} people have no employee code (needed for Keka and greytHR).{" "}
              <label className="underline cursor-pointer">Upload codes (CSV: email,employee_code)<input type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => codes(e.target.files[0])} data-testid="payroll-codes" /></label>
            </p>
          )}
          <Card>
            <CardHeader><CardTitle className="text-base">{month} · {data.rows.length} people</CardTitle></CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-sm" data-testid="payroll-table">
                <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Person</th><th>Code</th>{COLS.map(([k, l]) => <th key={k} className="text-right">{l}</th>)}<th className="text-right">Reimburse</th></tr></thead>
                <tbody>
                  {data.rows.map((r) => (
                    <tr key={r.user_id} className="border-t border-slate-100 dark:border-zinc-800 tabular-nums">
                      <td className="py-2">{r.name}{r.attendance_source === "assumed" && <span className="text-xs text-slate-500 dark:text-zinc-400"> · presence assumed</span>}</td>
                      <td>{r.employee_code || "–"}</td>
                      {COLS.map(([k]) => <td key={k} className="text-right">{r[k]}</td>)}
                      <td className="text-right">{Object.entries(r.reimbursements).map(([c, v]) => `${c} ${v}`).join(", ") || "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {data.rows.length === 0 && <p className="text-sm text-slate-500 dark:text-zinc-400 py-3" data-testid="payroll-empty">Nobody had joined by the end of this month.</p>}
              <p className="text-xs text-slate-500 dark:text-zinc-400 mt-3">LOP = unpaid leave + working days with no check-in and no leave. Check your payroll software's import template before the first run — see the help guide.</p>
            </CardContent>
          </Card>
        </>
      )}
      <PayrollSettings onSaved={load} />
    </div>
  );
}

function PayrollSettings({ onSaved }) {
  const [cfg, setCfg] = useState(null);
  useEffect(() => { api.get("/payroll/settings").then(({ data }) => setCfg(data)).catch(() => {}); }, []);
  if (!cfg) return null;
  const save = async () => {
    try { const { data } = await api.put("/payroll/settings", cfg); setCfg(data); toast.success("Saved"); onSaved(); } catch (e) { err(e); }
  };
  const tally = (k, v) => setCfg({ ...cfg, tally_attendance_types: { ...cfg.tally_attendance_types, [k]: v } });
  return (
    <Card data-testid="payroll-settings">
      <CardHeader><CardTitle className="text-base">Settings</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-sm">
        <label className="flex items-center gap-2"><input type="checkbox" checked={cfg.absent_is_lop} onChange={(e) => setCfg({ ...cfg, absent_is_lop: e.target.checked })} />
          Count absent days (no check-in, no leave) as loss-of-pay</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={cfg.overtime} onChange={(e) => setCfg({ ...cfg, overtime: e.target.checked })} />
          Count check-in time beyond the workday as overtime</label>
        <div>
          <div className="text-xs text-slate-500 dark:text-zinc-400 mb-1">Tally attendance type names (must match your Tally company)</div>
          <div className="grid sm:grid-cols-3 gap-2">
            {["present", "absent", "overtime"].map((k) => (
              <label key={k} className="text-xs">{k[0].toUpperCase() + k.slice(1)}
                <input value={cfg.tally_attendance_types[k] || ""} onChange={(e) => tally(k, e.target.value)}
                  className="mt-1 w-full border rounded-md px-2 py-1.5 bg-transparent text-sm dark:border-zinc-700" /></label>))}
          </div>
        </div>
        <Button size="sm" onClick={save} data-testid="payroll-settings-save">Save settings</Button>
      </CardContent>
    </Card>
  );
}
