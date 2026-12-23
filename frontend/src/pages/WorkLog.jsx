import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useWorkspace, downloadFile, fmtMinutes } from "../lib/workspace";
import { sendOrQueue } from "../lib/offline";
import CalendarImport from "../components/CalendarImport";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Textarea } from "../components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";
import { toast } from "sonner";
import {
  PlayIcon as Play, StopIcon as Stop, PlusIcon as Plus, SparkleIcon as Sparkle, DownloadSimpleIcon as Download,
  TrashIcon as Trash, CaretLeftIcon as Prev, CaretRightIcon as Next, TimerIcon as Timer,
} from "@phosphor-icons/react";

const NONE = "__none__";
const today = () => new Date().toISOString().slice(0, 10);
const mondayOf = (iso) => {
  const d = new Date(`${iso}T00:00:00Z`);
  const wd = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - wd);
  return d.toISOString().slice(0, 10);
};
const addDays = (iso, n) => { const d = new Date(`${iso}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const dayLabel = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", timeZone: "UTC" });

export default function WorkLog() {
  const { user } = useAuth();
  const { has } = useWorkspace();
  const isManager = ["supervisor", "hr", "super_admin"].includes(user.role);
  const [tasks, setTasks] = useState([]);
  const [people, setPeople] = useState([]);
  const [running, setRunning] = useState(null);
  const [taskId, setTaskId] = useState(NONE);
  const [note, setNote] = useState("");
  const [manual, setManual] = useState({ task: NONE, project: NONE, date: today(), hours: "", minutes: "", note: "" });
  const [projects, setProjects] = useState([]);
  const [projectId, setProjectId] = useState(NONE);
  const [weekStatus, setWeekStatus] = useState(null);
  const [week, setWeek] = useState(mondayOf(today()));
  const [person, setPerson] = useState(user.id);
  const [sheet, setSheet] = useState(null);
  const [entries, setEntries] = useState([]);
  const [draft, setDraft] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const myOpen = useMemo(() => tasks.filter((t) => t.assigned_to_user_id === user.id && t.status !== "done"), [tasks, user.id]);
  const viewingSelf = person === user.id;

  const loadTimer = useCallback(async () => {
    try { const { data } = await api.get("/time/running"); setRunning(data.running); } catch {}
  }, []);
  const loadSheet = useCallback(async () => {
    const params = viewingSelf ? { week_start: week } : { week_start: week, user_id: person };
    try {
      const [ts, en] = await Promise.all([
        api.get("/time/timesheet", { params }),
        api.get("/time/entries", { params: { start: week, end: addDays(week, 6), ...(viewingSelf ? {} : { user_id: person }) } }),
      ]);
      setSheet(ts.data); setEntries(en.data);
      const subs = await api.get("/timesheets", { params: viewingSelf ? {} : { user_id: person } }).catch(() => ({ data: [] }));
      setWeekStatus(subs.data.find((x) => x.week_start === week && x.user_id === person) || null);
    } catch (e) { toast.error(e?.response?.data?.detail || "Could not load timesheet"); }
  }, [week, person, viewingSelf]);

  useEffect(() => {
    api.get("/tasks").then(({ data }) => setTasks(data)).catch(() => {});
    api.get("/projects").then(({ data }) => setProjects(data)).catch(() => {});
    if (isManager && has("team_timesheets")) api.get("/users").then(({ data }) => setPeople(data)).catch(() => {});
    loadTimer();
    const onT = () => { loadTimer(); loadSheet(); };
    window.addEventListener("worklog:timer", onT);
    return () => window.removeEventListener("worklog:timer", onT);
  }, [isManager, has, loadTimer, loadSheet]);
  useEffect(() => { loadSheet(); }, [loadSheet]);

  const changed = () => window.dispatchEvent(new Event("worklog:timer"));

  const start = async () => {
    try {
      await api.post("/time/start", { task_id: taskId === NONE ? null : taskId, note: note || null,
                                      project_id: projectId === NONE ? null : projectId });
      setNote(""); changed(); toast.success("Timer started");
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const stop = async () => {
    try { await api.post("/time/stop", {}); changed(); toast.success("Timer stopped"); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const addManual = async () => {
    const minutes = (Number(manual.hours) || 0) * 60 + (Number(manual.minutes) || 0);
    if (minutes < 1) { toast.error("Enter the time spent"); return; }
    try {
      const res = await sendOrQueue("time", {
        task_id: manual.task === NONE ? null : manual.task, date: manual.date, minutes, note: manual.note || null,
        project_id: manual.project === NONE ? null : manual.project,
      });
      setManual({ ...manual, hours: "", minutes: "", note: "" });
      if (res.queued) toast.success("Saved on this device — it will sync when you're back online");
      else { changed(); toast.success("Time logged"); }
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const remove = async (id) => {
    try { await api.delete(`/time/entries/${id}`); changed(); } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const makeDraft = async () => {
    setDrafting(true);
    try { const { data } = await api.post("/worklog/draft", {}); setDraft(data.draft); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); } finally { setDrafting(false); }
  };
  const submitDraft = async () => {
    if (draft.trim().length < 5) return;
    setSubmitting(true);
    try {
      const res = await sendOrQueue("update", { raw_message: draft, date: today() });
      toast.success(res.queued ? "Saved on this device — it will be submitted when you're back online" : "Submitted as today's daily update");
      setDraft("");
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); } finally { setSubmitting(false); }
  };
  const submitWeek = async () => {
    try { await api.post("/timesheets/submit", { week_start: week }); toast.success("Week submitted for approval"); loadSheet(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const exportCsv = (all) => downloadFile("/time/export.csv",
    { start: week, end: addDays(week, 6), ...(all ? { all_people: true } : viewingSelf ? {} : { user_id: person }) },
    `timesheet-${week}${all ? "-team" : ""}.csv`).catch(() => toast.error("Export failed"));

  const ProjectSelect = ({ value, onChange, testid }) => projects.length === 0 ? null : (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger data-testid={testid}><SelectValue placeholder="Project" /></SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>No project (or the task's)</SelectItem>
        {projects.map((p) => <SelectItem key={p.id} value={p.id}>{p.client_name ? `${p.client_name} · ` : ""}{p.name}{p.billable ? " · billable" : ""}</SelectItem>)}
      </SelectContent>
    </Select>
  );

  const TaskSelect = ({ value, onChange, testid }) => (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger data-testid={testid}><SelectValue placeholder="Task" /></SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>General work (no task)</SelectItem>
        {myOpen.map((t) => <SelectItem key={t.id} value={t.id}>{t.title}</SelectItem>)}
      </SelectContent>
    </Select>
  );

  return (
    <div className="space-y-6 max-w-5xl" data-testid="worklog-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Work log</h1>
        <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Track time with one click — moving your task to <em>In progress</em> starts its timer automatically, finishing it stops the timer.</p>
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base flex items-center gap-2"><Timer size={18} /> Timer</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            {running ? (
              <div className="flex items-center justify-between gap-3">
                <div>
                  <div className="text-sm font-medium">{running.task_title || "General work"}</div>
                  <div className="text-xs text-slate-500 dark:text-zinc-400">since {new Date(running.started_at).toLocaleTimeString()} · {running.source === "auto" ? "auto-started" : "manual"}</div>
                </div>
                <Button onClick={stop} variant="destructive" data-testid="wl-stop"><Stop size={16} weight="fill" className="mr-1" /> Stop</Button>
              </div>
            ) : (
              <>
                <TaskSelect value={taskId} onChange={setTaskId} testid="wl-task" />
                <ProjectSelect value={projectId} onChange={setProjectId} testid="wl-project" />
                <Input placeholder="What are you working on? (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
                <Button onClick={start} className="w-full" data-testid="wl-start"><Play size={16} weight="fill" className="mr-1" /> Start timer</Button>
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-base flex items-center gap-2"><Plus size={18} /> Add time manually</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <TaskSelect value={manual.task} onChange={(v) => setManual({ ...manual, task: v })} testid="wl-manual-task" />
            <ProjectSelect value={manual.project} onChange={(v) => setManual({ ...manual, project: v })} testid="wl-manual-project" />
            <div className="grid grid-cols-3 gap-2">
              <div><Label className="text-xs">Date</Label><Input type="date" max={today()} value={manual.date} onChange={(e) => setManual({ ...manual, date: e.target.value })} /></div>
              <div><Label className="text-xs">Hours</Label><Input type="number" min="0" max="12" value={manual.hours} onChange={(e) => setManual({ ...manual, hours: e.target.value })} data-testid="wl-hours" /></div>
              <div><Label className="text-xs">Minutes</Label><Input type="number" min="0" max="59" value={manual.minutes} onChange={(e) => setManual({ ...manual, minutes: e.target.value })} data-testid="wl-minutes" /></div>
            </div>
            <Input placeholder="Note (optional)" value={manual.note} onChange={(e) => setManual({ ...manual, note: e.target.value })} />
            <Button variant="outline" onClick={addManual} className="w-full" data-testid="wl-add">Log time</Button>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0">
          <CardTitle className="text-base flex items-center gap-2"><Sparkle size={18} weight="fill" className="text-violet-500" /> Today's log</CardTitle>
          <Button size="sm" onClick={makeDraft} disabled={drafting} className="ai-gradient" data-testid="wl-draft">
            <Sparkle size={14} weight="fill" className="mr-1" /> {drafting ? "Drafting…" : "Draft from my activity"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {draft ? (
            <>
              <Textarea rows={7} value={draft} onChange={(e) => setDraft(e.target.value)} data-testid="wl-draft-text" />
              <div className="flex gap-2">
                <Button onClick={submitDraft} disabled={submitting} data-testid="wl-submit-draft">{submitting ? "Submitting…" : "Submit as daily update"}</Button>
                <Button variant="ghost" onClick={() => setDraft("")}>Discard</Button>
              </div>
            </>
          ) : (
            <p className="text-sm text-slate-500 dark:text-zinc-400">AI writes your daily log from tracked time and task changes. You review and edit it before anything is submitted.</p>
          )}
        </CardContent>
      </Card>

      <CalendarImport projects={projects} onLogged={loadSheet} />

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
          <div className="flex items-center gap-2">
            <Button size="icon" variant="ghost" onClick={() => setWeek(addDays(week, -7))}><Prev size={16} /></Button>
            <CardTitle className="text-base">Week of {week}</CardTitle>
            <Button size="icon" variant="ghost" onClick={() => setWeek(addDays(week, 7))} disabled={addDays(week, 7) > today()}><Next size={16} /></Button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {people.length > 0 && (
              <Select value={person} onValueChange={setPerson}>
                <SelectTrigger className="w-48" data-testid="wl-person"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {people.map((p) => <SelectItem key={p.id} value={p.id}>{p.id === user.id ? `${p.name} (me)` : p.name}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
            {weekStatus && (
              <span className={`text-xs px-2 py-1 rounded-full ${weekStatus.status === "approved" ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300" : weekStatus.status === "rejected" ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300" : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"}`}
                    title={weekStatus.decision_note || ""} data-testid="wl-week-status">
                {weekStatus.status === "rejected" ? "Sent back" : weekStatus.status[0].toUpperCase() + weekStatus.status.slice(1)}
                {weekStatus.decision_note ? `: ${weekStatus.decision_note}` : ""}
              </span>
            )}
            {viewingSelf && (!weekStatus || weekStatus.status === "rejected") && sheet?.total_minutes > 0 && (
              <Button size="sm" onClick={submitWeek} data-testid="wl-submit-week">Submit week</Button>
            )}
            {has("timesheet_export") && <Button size="sm" variant="outline" onClick={() => exportCsv(false)} data-testid="wl-export"><Download size={14} className="mr-1" /> CSV</Button>}
            {people.length > 0 && <Button size="sm" variant="outline" onClick={() => exportCsv(true)}><Download size={14} className="mr-1" /> Team CSV</Button>}
          </div>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          {sheet && (
            <table className="w-full text-sm" data-testid="wl-timesheet">
              <thead>
                <tr className="text-left text-xs text-slate-500 dark:text-zinc-400">
                  <th className="py-2 pr-2 font-medium">Task</th>
                  {sheet.days.map((d) => <th key={d} className="py-2 px-1 font-medium text-right">{dayLabel(d)}</th>)}
                  <th className="py-2 pl-2 font-medium text-right">Total</th>
                </tr>
              </thead>
              <tbody>
                {sheet.rows.length === 0 && <tr><td colSpan={9} className="py-6 text-center text-slate-500 dark:text-zinc-400">No time logged this week.</td></tr>}
                {sheet.rows.map((r) => (
                  <tr key={`${r.task_id || "none"}-${r.project_id || ""}`} className="border-t border-slate-100 dark:border-zinc-800">
                    <td className="py-2 pr-2 max-w-[220px] truncate">{r.title}{r.project_name && <span className="block text-[11px] text-slate-500 dark:text-zinc-400">{r.project_name}</span>}</td>
                    {sheet.days.map((d) => <td key={d} className="py-2 px-1 text-right tabular-nums text-slate-600 dark:text-zinc-300">{r.minutes_by_day[d] ? fmtMinutes(r.minutes_by_day[d]) : "–"}</td>)}
                    <td className="py-2 pl-2 text-right font-medium tabular-nums">{fmtMinutes(r.total)}</td>
                  </tr>
                ))}
              </tbody>
              {sheet.rows.length > 0 && (
                <tfoot>
                  <tr className="border-t-2 border-slate-200 dark:border-zinc-700 font-semibold">
                    <td className="py-2">Total</td>
                    {sheet.days.map((d) => <td key={d} className="py-2 px-1 text-right tabular-nums">{sheet.totals_by_day[d] ? fmtMinutes(sheet.totals_by_day[d]) : "–"}</td>)}
                    <td className="py-2 pl-2 text-right tabular-nums">{fmtMinutes(sheet.total_minutes)}{sheet.billable_minutes > 0 && <div className="text-[11px] font-normal text-emerald-700 dark:text-emerald-400">{fmtMinutes(sheet.billable_minutes)} billable</div>}</td>
                  </tr>
                </tfoot>
              )}
            </table>
          )}
          {entries.length > 0 && (
            <div className="mt-6">
              <div className="label-eyebrow mb-2">Entries</div>
              <div className="divide-y divide-slate-100 dark:divide-zinc-800">
                {entries.map((e) => (
                  <div key={e.id} className="flex items-center gap-3 py-2 text-sm">
                    <span className="w-24 text-slate-500 dark:text-zinc-400">{e.date}</span>
                    <span className="flex-1 truncate">{e.project_name && <span className="text-xs text-slate-500 dark:text-zinc-400 mr-1">[{e.project_name}{e.billable ? " $" : ""}]</span>}{e.task_title || "General work"}{e.note ? <span className="text-slate-500 dark:text-zinc-400"> — {e.note}</span> : null}</span>
                    <span className="text-xs px-2 py-0.5 rounded-full bg-slate-100 dark:bg-zinc-800">{e.source}</span>
                    <span className="w-16 text-right tabular-nums">{e.minutes == null ? "running" : fmtMinutes(e.minutes)}</span>
                    {(viewingSelf || isManager) && e.minutes != null && !e.locked && (!weekStatus || weekStatus.status === "rejected") && (
                      <button onClick={() => remove(e.id)} className="text-slate-400 hover:text-red-600" title="Delete entry"><Trash size={14} /></button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
