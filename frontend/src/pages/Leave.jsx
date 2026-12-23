import React, { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Textarea } from "../components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "../components/ui/dialog";
import { PlusIcon as Plus, CheckCircleIcon as CheckCircle, XCircleIcon as XCircle, UploadSimpleIcon as Upload } from "@phosphor-icons/react";
import { toast } from "sonner";

const FALLBACK_TYPES = [{ name: "Annual" }, { name: "Sick" }, { name: "Personal" }];
const readFile = (file) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsText(file); });

function LeaveSetup({ onChange }) {
  const [form, setForm] = useState({ name: "", days_per_year: 12, carry_forward_max: 0, needs_approval: true, paid: true });
  const [hol, setHol] = useState({ date: "", name: "", applies_to: "all" });
  const importCsv = async (path, file) => {
    if (!file) return;
    try {
      const { data } = await api.post(path, { csv: await readFile(file) });
      toast.success(`Imported ${data.saved}`);
      data.errors.slice(0, 3).forEach((e) => toast.error(`Row ${e.row}: ${e.error}`));
      onChange();
    } catch (e) { toast.error(e?.response?.data?.detail || "Import failed"); }
  };
  const saveType = async () => {
    try { await api.post("/leave-types", { ...form, days_per_year: Number(form.days_per_year), carry_forward_max: Number(form.carry_forward_max) }); toast.success("Leave type saved"); onChange(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const addHoliday = async () => {
    try { await api.post("/holidays", hol); toast.success("Holiday added"); setHol({ ...hol, date: "", name: "" }); onChange(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const carry = async () => {
    try { const { data } = await api.post("/leave/carry-forward", {}); toast.success(`Carry-forward done for ${data.year} (${data.records} balances)`); onChange(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  return (
    <Card data-testid="leave-setup">
      <CardHeader><CardTitle className="text-base">Leave setup (HR)</CardTitle></CardHeader>
      <CardContent className="space-y-4 text-sm">
        <p className="text-slate-500 dark:text-zinc-400">Import the setup kit's <code>leave-types.csv</code> and <code>leave-holidays.csv</code>, or add them one by one. Holidays apply to everyone (<em>all</em>) or to a region / office set in each person's policy.</p>
        <div className="flex flex-wrap gap-2">
          <label className="inline-flex items-center gap-1 px-3 py-1.5 border rounded-md cursor-pointer dark:border-zinc-700"><Upload size={14} /> Leave types CSV
            <input type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => importCsv("/leave-types/import", e.target.files[0])} data-testid="import-leave-types" /></label>
          <label className="inline-flex items-center gap-1 px-3 py-1.5 border rounded-md cursor-pointer dark:border-zinc-700"><Upload size={14} /> Holidays CSV
            <input type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => importCsv("/holidays/import", e.target.files[0])} data-testid="import-holidays" /></label>
          <Button size="sm" variant="outline" onClick={carry}>Run carry-forward for this year</Button>
        </div>
        <div className="grid sm:grid-cols-6 gap-2 items-end">
          <div className="sm:col-span-2"><Label className="text-xs">Leave type</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Casual leave" /></div>
          <div><Label className="text-xs">Days / year</Label><Input type="number" min="0" value={form.days_per_year} onChange={(e) => setForm({ ...form, days_per_year: e.target.value })} /></div>
          <div><Label className="text-xs">Carry max</Label><Input type="number" min="0" value={form.carry_forward_max} onChange={(e) => setForm({ ...form, carry_forward_max: e.target.value })} /></div>
          <div className="text-xs space-y-1">
            <label className="flex gap-1 items-center"><input type="checkbox" checked={form.paid} onChange={(e) => setForm({ ...form, paid: e.target.checked })} /> Paid</label>
            <label className="flex gap-1 items-center"><input type="checkbox" checked={form.needs_approval} onChange={(e) => setForm({ ...form, needs_approval: e.target.checked })} /> Needs approval</label>
          </div>
          <Button size="sm" onClick={saveType} disabled={!form.name.trim()}>Save type</Button>
        </div>
        <div className="grid sm:grid-cols-6 gap-2 items-end">
          <div><Label className="text-xs">Holiday date</Label><Input type="date" value={hol.date} onChange={(e) => setHol({ ...hol, date: e.target.value })} /></div>
          <div className="sm:col-span-2"><Label className="text-xs">Name</Label><Input value={hol.name} onChange={(e) => setHol({ ...hol, name: e.target.value })} placeholder="Diwali" /></div>
          <div className="sm:col-span-2"><Label className="text-xs">Applies to</Label><Input value={hol.applies_to} onChange={(e) => setHol({ ...hol, applies_to: e.target.value })} placeholder="all, or a region / office" /></div>
          <Button size="sm" onClick={addHoliday} disabled={!hol.date || !hol.name.trim()}>Add holiday</Button>
        </div>
      </CardContent>
    </Card>
  );
}

export default function Leave() {
  const { user } = useAuth();
  const [items, setItems] = useState([]);
  const [peopleMap, setPeopleMap] = useState({});
  const [types, setTypes] = useState([]);
  const [balances, setBalances] = useState([]);
  const [holidays, setHolidays] = useState([]);
  const [filter, setFilter] = useState("all");
  const [show, setShow] = useState(false);
  const [form, setForm] = useState({ start_date: "", end_date: "", leave_type: "", reason: "" });
  const isHR = ["hr", "super_admin"].includes(user.role);
  const isAdmin = ["hr", "super_admin", "supervisor"].includes(user.role);

  const load = useCallback(async () => {
    const [l, u, t, b, h, h2] = await Promise.all([
      api.get("/leaves"), api.get("/users"), api.get("/leave-types").catch(() => ({ data: [] })),
      api.get("/leave/balances").catch(() => ({ data: { types: [] } })), api.get("/holidays", { params: { mine: true } }).catch(() => ({ data: [] })),
      api.get("/holidays", { params: { mine: true, year: new Date().getFullYear() + 1 } }).catch(() => ({ data: [] })),
    ]);
    setItems(l.data);
    const m = {}; u.data.forEach((p) => { m[p.id] = p; });
    setPeopleMap(m);
    setTypes(t.data.filter((x) => x.active !== false));
    setBalances(b.data.types);
    setHolidays([...h.data, ...h2.data]);
  }, []);
  useEffect(() => { load(); }, [load]);

  const typeOptions = types.length ? types : FALLBACK_TYPES;
  const open = () => { setForm((f) => ({ ...f, leave_type: f.leave_type || typeOptions[0].name })); setShow(true); };

  const submit = async () => {
    try {
      const { data } = await api.post("/leaves", form);
      toast.success(data.status === "approved" ? `Approved · ${data.days} day(s)` : `Leave requested · ${data.days} working day(s)`);
      setShow(false);
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  const decide = async (id, approved) => {
    try {
      await api.post(`/leaves/${id}/approve`, { approved });
      toast.success(approved ? "Approved" : "Rejected");
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  const today = new Date().toISOString().slice(0, 10);
  const upcoming = holidays.filter((h) => h.date >= today).slice(0, 6);

  return (
    <div className="space-y-6" data-testid="leave-page">
      <div className="flex justify-between items-center">
        <h1 className="text-3xl font-bold tracking-tight">Leave</h1>
        <Button onClick={open} data-testid="request-leave-btn"><Plus size={16} className="mr-1" /> Request leave</Button>
      </div>

      {(balances.length > 0 || upcoming.length > 0) && (
        <div className="grid md:grid-cols-3 gap-4">
          {balances.length > 0 && (
            <Card className="md:col-span-2" data-testid="leave-balances">
              <CardHeader><CardTitle className="text-base">My balances · {new Date().getFullYear()}</CardTitle></CardHeader>
              <CardContent className="grid sm:grid-cols-2 gap-3">
                {balances.map((b) => (
                  <div key={b.code} className="rounded-md border border-slate-200 dark:border-zinc-800 p-3">
                    <div className="flex justify-between text-sm font-medium"><span>{b.name}</span><span>{b.limited ? `${b.available} left` : "No limit"}</span></div>
                    <div className="text-xs text-slate-500 dark:text-zinc-400 mt-1">
                      {b.quota} / year{b.carried ? ` + ${b.carried} carried` : ""}{b.adjustments ? ` ${b.adjustments > 0 ? "+" : ""}${b.adjustments} adjusted` : ""} · {b.used} used{b.pending ? ` · ${b.pending} pending` : ""}{!b.paid ? " · unpaid" : ""}
                    </div>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
          {upcoming.length > 0 && (
            <Card data-testid="leave-holidays">
              <CardHeader><CardTitle className="text-base">Upcoming holidays</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-sm">
                {upcoming.map((h) => <div key={h.id} className="flex justify-between"><span>{h.name}</span><span className="text-slate-500 dark:text-zinc-400">{h.date}</span></div>)}
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {isHR && <LeaveSetup onChange={load} />}

      <div className="flex items-center justify-between gap-3 flex-wrap">
        {isAdmin && items.length > 0 && (
          <div className="flex gap-1 text-xs">
            {["all", "pending", "approved", "rejected"].map((s) => (
              <button
                key={s}
                onClick={() => setFilter(s)}
                className={`px-3 py-1.5 rounded-md border ${filter === s ? "bg-slate-900 text-white border-slate-900" : "bg-white dark:bg-zinc-900 text-slate-600 dark:text-zinc-300 border-slate-200 dark:border-zinc-800"}`}
                data-testid={`leave-filter-${s}`}
              >
                {s} {s !== "all" && `(${items.filter((l) => l.status === s).length})`}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="space-y-2">
        {items.length === 0 && <div className="text-sm text-slate-500 dark:text-zinc-400">No leave requests.</div>}
        {items.filter((l) => filter === "all" || l.status === filter).map((l) => {
          const person = peopleMap[l.user_id];
          const mine = l.user_id === user.id;
          return (
            <div key={l.id} className="bg-white dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 rounded-lg p-4 flex items-center gap-3" data-testid={`leave-${l.id}`}>
              {!mine && person && (
                <div className="w-9 h-9 rounded-md flex items-center justify-center text-white text-sm font-semibold flex-shrink-0" style={{ background: "#4F46E5" }}>
                  {person.name?.[0]?.toUpperCase()}
                </div>
              )}
              <div className="flex-1 min-w-0">
                {!mine && person && <div className="text-sm font-medium">{person.name} <span className="text-xs text-slate-500 dark:text-zinc-400 font-normal">· {person.email}</span></div>}
                <div className="text-sm">{l.start_date} → {l.end_date}{l.days != null && <span className="text-slate-500 dark:text-zinc-400"> · {l.days} working day{l.days === 1 ? "" : "s"}</span>}</div>
                <div className="text-xs text-slate-500 dark:text-zinc-400">{l.leave_type}{l.paid === false ? " (unpaid)" : ""} {l.reason && `· ${l.reason}`}</div>
              </div>
              <div className={`text-xs font-medium uppercase ${l.status === "approved" ? "text-emerald-600" : l.status === "rejected" ? "text-red-600" : "text-amber-600"}`}>{l.status}</div>
              {!mine && l.status === "pending" && (
                <>
                  <Button size="sm" onClick={() => decide(l.id, true)} data-testid={`leave-approve-${l.id}`}><CheckCircle size={14} className="mr-1" /> Approve</Button>
                  <Button size="sm" variant="outline" onClick={() => decide(l.id, false)} data-testid={`leave-reject-${l.id}`}><XCircle size={14} className="mr-1" /> Reject</Button>
                </>
              )}
            </div>
          );
        })}
      </div>

      <Dialog open={show} onOpenChange={setShow}>
        <DialogContent data-testid="leave-dialog">
          <DialogHeader><DialogTitle>Request leave</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div><Label>Start</Label><Input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} data-testid="leave-start" /></div>
              <div><Label>End</Label><Input type="date" value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} data-testid="leave-end" /></div>
            </div>
            <div>
              <Label>Type</Label>
              <Select value={form.leave_type} onValueChange={(v) => setForm({ ...form, leave_type: v })}>
                <SelectTrigger data-testid="leave-type"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {typeOptions.map((t) => {
                    const b = balances.find((x) => x.name === t.name);
                    return <SelectItem key={t.name} value={t.name}>{t.name}{b && b.limited ? ` · ${b.available} left` : ""}</SelectItem>;
                  })}
                </SelectContent>
              </Select>
            </div>
            <p className="text-xs text-slate-500 dark:text-zinc-400">Weekly off days and holidays inside the dates are not counted.</p>
            <div><Label>Reason (optional)</Label><Textarea value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} rows={2} /></div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShow(false)}>Cancel</Button>
            <Button onClick={submit} data-testid="leave-submit">Submit</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
