import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { CaretLeftIcon as CaretLeft, CaretRightIcon as CaretRight } from "@phosphor-icons/react";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");
const iso = (d) => d.toISOString().slice(0, 10);
const addDays = (s, n) => { const d = new Date(`${s}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return iso(d); };
const mondayOf = (d = new Date()) => { const x = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); x.setUTCDate(x.getUTCDate() - ((x.getUTCDay() + 6) % 7)); return iso(x); };
const dayLabel = (s) => new Date(`${s}T00:00:00Z`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", timeZone: "UTC" });
const ATT = { on_time: "on time", late: "late", missed: "missed", upcoming: "" };
const FLAG = { leave: "On leave", off: "Off", holiday: "Holiday" };

function MyShifts({ week }) {
  const [rows, setRows] = useState([]);
  const [swaps, setSwaps] = useState([]);
  const [people, setPeople] = useState([]);
  const [ask, setAsk] = useState(null);
  const { user } = useAuth();
  const load = useCallback(() => {
    api.get("/roster/mine", { params: { start: week, end: addDays(week, 27) } }).then(({ data }) => setRows(data)).catch(() => {});
    api.get("/roster/swaps").then(({ data }) => setSwaps(data)).catch(() => {});
  }, [week]);
  useEffect(() => { load(); api.get("/users").then(({ data }) => setPeople(data.filter((p) => p.active !== false))).catch(() => {}); }, [load]);
  const propose = async () => {
    try { await api.post("/roster/swaps", { roster_id: ask.id, with_user_id: ask.with }); toast.success("Swap request sent"); setAsk(null); load(); } catch (e) { err(e); }
  };
  const act = async (id, action) => { try { await api.post(`/roster/swaps/${id}`, { action }); load(); } catch (e) { err(e); } };
  const name = (id) => people.find((p) => p.id === id)?.name || "a colleague";
  return (
    <Card data-testid="my-shifts">
      <CardHeader><CardTitle className="text-base">My shifts (next 4 weeks)</CardTitle></CardHeader>
      <CardContent className="space-y-2 text-sm">
        {rows.length === 0 && <p className="text-slate-500 dark:text-zinc-400">No published shifts.</p>}
        {rows.map((r) => (
          <div key={r.id} className="flex flex-wrap items-center gap-3 border-t border-slate-100 dark:border-zinc-800 pt-2">
            <span className="w-28">{dayLabel(r.date)}</span>
            <span className="flex-1">{r.shift?.name} · {r.shift?.start}–{r.shift?.end}{r.shift?.overnight ? " (next day)" : ""}</span>
            {r.date >= iso(new Date()) && (ask?.id === r.id ? (
              <>
                <select className="border rounded-md px-2 py-1 bg-transparent dark:border-zinc-700" value={ask.with || ""} onChange={(e) => setAsk({ ...ask, with: e.target.value })}>
                  <option value="">Swap with…</option>
                  {people.filter((p) => p.id !== user.id).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <Button size="sm" onClick={propose} disabled={!ask.with}>Ask</Button>
              </>
            ) : <button className="text-xs underline" onClick={() => setAsk({ id: r.id })}>Ask to swap</button>)}
          </div>
        ))}
        {swaps.filter((s) => ["proposed", "accepted"].includes(s.status)).map((s) => (
          <div key={s.id} className="flex flex-wrap items-center gap-3 rounded-md bg-slate-50 dark:bg-zinc-800 px-3 py-2" data-testid="swap-row">
            <span className="flex-1">Swap: {name(s.from_user_id)} → {name(s.to_user_id)} · {s.status}</span>
            {s.status === "proposed" && s.to_user_id === user.id && <><Button size="sm" onClick={() => act(s.id, "accept")} data-testid="swap-accept">Accept</Button><Button size="sm" variant="outline" onClick={() => act(s.id, "decline")}>Decline</Button></>}
            {s.status === "proposed" && s.from_user_id === user.id && <Button size="sm" variant="outline" onClick={() => act(s.id, "cancel")}>Cancel</Button>}
            {s.status === "accepted" && user.role !== "employee" && s.from_user_id !== user.id && s.to_user_id !== user.id &&
              <><Button size="sm" onClick={() => act(s.id, "approve")} data-testid="swap-approve">Approve</Button><Button size="sm" variant="outline" onClick={() => act(s.id, "reject")}>Reject</Button></>}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function ShiftSetup({ onChange }) {
  const [f, setF] = useState({ name: "", start: "09:00", end: "18:00", break_minutes: 60 });
  const add = async () => { try { await api.post("/shifts", { ...f, break_minutes: Number(f.break_minutes) }); toast.success("Shift added"); setF({ ...f, name: "" }); onChange(); } catch (e) { err(e); } };
  return (
    <div className="grid sm:grid-cols-5 gap-2 items-end text-sm" data-testid="shift-setup">
      <div><Label className="text-xs">Shift name</Label><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Morning" data-testid="shift-name" /></div>
      <div><Label className="text-xs">Starts</Label><Input type="time" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></div>
      <div><Label className="text-xs">Ends</Label><Input type="time" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></div>
      <div><Label className="text-xs">Break (min)</Label><Input type="number" value={f.break_minutes} onChange={(e) => setF({ ...f, break_minutes: e.target.value })} /></div>
      <Button size="sm" onClick={add} disabled={!f.name.trim()} data-testid="shift-add">Add shift</Button>
    </div>
  );
}

/** Shift rosters (roadmap 4.5). */
export default function Roster() {
  const { user } = useAuth();
  const isManager = ["super_admin", "hr", "supervisor"].includes(user.role);
  const [week, setWeek] = useState(mondayOf());
  const [grid, setGrid] = useState(null);
  const [brush, setBrush] = useState("");
  const days = Array.from({ length: 7 }, (_, i) => addDays(week, i));

  const load = useCallback(() => {
    if (!isManager) return;
    api.get("/roster", { params: { start: week, end: addDays(week, 6) } }).then(({ data }) => setGrid(data)).catch(err);
  }, [week, isManager]);
  useEffect(() => { load(); }, [load]);

  const paint = async (uid, day) => {
    if (!brush) { toast.message("Pick a shift (or Clear) first, then click the days"); return; }
    try {
      const { data } = await api.post("/roster/assign", { user_ids: [uid], dates: [day], shift_id: brush === "clear" ? null : brush });
      data.skipped.forEach((s) => toast.error(`${s.user} ${s.date}: ${s.reason}`));
      load();
    } catch (e) { err(e); }
  };
  const publish = async () => {
    try { const { data } = await api.post("/roster/publish", { start: week, end: addDays(week, 6) }); toast.success(`Published ${data.published} shift(s) to ${data.people} people`); load(); } catch (e) { err(e); }
  };
  const cell = (uid, day) => grid.roster.find((r) => r.user_id === uid && r.date === day);
  const shiftOf = (id) => grid.shifts.find((s) => s.id === id);

  return (
    <div className="space-y-6" data-testid="roster-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Shift roster</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Plan, publish, and see who turned up on time.</p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="icon" variant="outline" onClick={() => setWeek(addDays(week, -7))} aria-label="Previous week"><CaretLeft size={16} /></Button>
          <span className="text-sm w-36 text-center">Week of {week}</span>
          <Button size="icon" variant="outline" onClick={() => setWeek(addDays(week, 7))} aria-label="Next week"><CaretRight size={16} /></Button>
        </div>
      </div>
      <MyShifts week={mondayOf()} />
      {isManager && grid && (
        <Card data-testid="roster-grid">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
            <CardTitle className="text-base">Team roster</CardTitle>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <select className="border rounded-md px-2 py-1.5 bg-transparent dark:border-zinc-700" value={brush} onChange={(e) => setBrush(e.target.value)} data-testid="roster-brush">
                <option value="">Pick a shift to place…</option>
                {grid.shifts.filter((s) => s.active).map((s) => <option key={s.id} value={s.id}>{s.name} {s.start}–{s.end}</option>)}
                <option value="clear">Clear</option>
              </select>
              <Button size="sm" onClick={publish} disabled={!grid.drafts} data-testid="roster-publish">Publish{grid.drafts ? ` (${grid.drafts} draft)` : ""}</Button>
            </div>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-sm border-separate border-spacing-[2px]">
              <thead><tr><th className="text-left text-xs text-slate-500 dark:text-zinc-400 font-medium w-40">Person</th>
                {days.map((d) => <th key={d} className="text-xs text-slate-500 dark:text-zinc-400 font-medium">{dayLabel(d)}</th>)}</tr></thead>
              <tbody>
                {grid.people.map((p) => (
                  <tr key={p.id}>
                    <td className="pr-2 truncate">{p.name}</td>
                    {days.map((d) => {
                      const r = cell(p.id, d);
                      const s = r && shiftOf(r.shift_id);
                      const flag = p.flags[d];
                      return (
                        <td key={d} onClick={() => paint(p.id, d)} data-testid={`cell-${p.id}-${d}`}
                            className={`h-12 min-w-[92px] rounded-md px-2 align-top cursor-pointer border ${r?.status === "draft" ? "border-dashed border-slate-400 dark:border-zinc-500" : "border-slate-200 dark:border-zinc-800"} ${flag ? "bg-slate-50 dark:bg-zinc-800/60" : ""}`}>
                          {s ? <div><div className="font-medium">{s.name}</div><div className="text-[11px] text-slate-500 dark:text-zinc-400">{s.start}–{s.end}{r.attendance && ATT[r.attendance.state] ? ` · ${ATT[r.attendance.state]}${r.attendance.minutes ? ` ${r.attendance.minutes}m` : ""}` : ""}</div></div>
                            : flag ? <div className="text-[11px] text-slate-500 dark:text-zinc-400 pt-1">{FLAG[flag]}</div> : null}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-xs text-slate-500 dark:text-zinc-400 mt-2">Dashed = draft (people can't see it until you publish). Approved leave days can't be rostered.</p>
            {["super_admin", "hr"].includes(user.role) && <div className="mt-4"><ShiftSetup onChange={load} /></div>}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
