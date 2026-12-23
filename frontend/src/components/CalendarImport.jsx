import React, { useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { fmtMinutes } from "../lib/workspace";
import { Button } from "./ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";
import { CalendarCheckIcon as CalendarCheck, UploadSimpleIcon as Upload } from "@phosphor-icons/react";

const iso = (d) => d.toISOString().slice(0, 10);

/** Turn calendar meetings into work-log entries (roadmap 3.3). Nothing is logged until you tick and confirm. */
export default function CalendarImport({ projects = [], onLogged }) {
  const [meetings, setMeetings] = useState(null);
  const [pick, setPick] = useState({});
  const [project, setProject] = useState("");
  const [busy, setBusy] = useState(false);
  const end = iso(new Date());
  const start = iso(new Date(Date.now() - 6 * 86400000));

  const show = (data) => {
    setMeetings(data.meetings);
    setPick(Object.fromEntries(data.meetings.filter((m) => !m.logged).map((m) => [m.key, true])));
  };
  const fromFeed = async () => {
    setBusy(true);
    try { show((await api.get("/calendar/suggestions", { params: { start, end } })).data); }
    catch (e) { toast.error(e?.response?.data?.detail || "Couldn't read your calendar"); } finally { setBusy(false); }
  };
  const fromFile = async (file) => {
    if (!file) return;
    setBusy(true);
    try { show((await api.post("/calendar/upload", { ics: await file.text(), start, end })).data); }
    catch (e) { toast.error(e?.response?.data?.detail || "Couldn't read that file"); } finally { setBusy(false); }
  };
  const log = async () => {
    const items = meetings.filter((m) => pick[m.key]).map(({ key, title, date, minutes }) => ({ key, title, date, minutes, project_id: project || null }));
    try {
      const { data } = await api.post("/calendar/log", { items });
      toast.success(`Logged ${data.created} meeting(s)${data.already_logged ? `, ${data.already_logged} were already logged` : ""}`);
      data.errors.slice(0, 2).forEach((e) => toast.error(e.error));
      setMeetings(null); onLogged && onLogged();
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  return (
    <Card data-testid="calendar-import">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
        <CardTitle className="text-base flex items-center gap-2"><CalendarCheck size={18} /> Meetings from your calendar (last 7 days)</CardTitle>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={fromFeed} disabled={busy} data-testid="calendar-fetch">From connected calendar</Button>
          <label className="inline-flex items-center gap-1 px-3 py-1.5 text-sm border rounded-md cursor-pointer dark:border-zinc-700"><Upload size={14} /> .ics file
            <input type="file" accept=".ics,text/calendar" className="hidden" onChange={(e) => fromFile(e.target.files[0])} data-testid="calendar-file" /></label>
        </div>
      </CardHeader>
      <CardContent className="text-sm">
        {!meetings ? <p className="text-slate-500 dark:text-zinc-400">Pull your meetings in, tick the ones to log, and they become time entries. Connect a calendar under History → Calendar.</p> : (
          <div className="space-y-2">
            {meetings.length === 0 && <p className="text-slate-500 dark:text-zinc-400">No meetings in this range.</p>}
            {meetings.map((m) => (
              <label key={m.key} className={`flex items-center gap-3 py-1 ${m.logged ? "opacity-50" : ""}`}>
                <input type="checkbox" disabled={m.logged} checked={!!pick[m.key]} onChange={(e) => setPick({ ...pick, [m.key]: e.target.checked })} />
                <span className="w-24 text-slate-500 dark:text-zinc-400">{m.date}</span>
                <span className="flex-1 truncate">{m.title}</span>
                <span className="tabular-nums">{fmtMinutes(m.minutes)}</span>
                {m.logged && <span className="text-xs">logged</span>}
              </label>
            ))}
            {meetings.some((m) => !m.logged) && (
              <div className="flex flex-wrap gap-2 pt-2 items-center">
                {projects.length > 0 && (
                  <select value={project} onChange={(e) => setProject(e.target.value)} className="border rounded-md px-2 py-1.5 bg-transparent dark:border-zinc-700">
                    <option value="">No project</option>
                    {projects.map((p) => <option key={p.id} value={p.id}>{p.client_name ? `${p.client_name} · ` : ""}{p.name}</option>)}
                  </select>
                )}
                <Button size="sm" onClick={log} disabled={!Object.values(pick).some(Boolean)} data-testid="calendar-log">Log selected</Button>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
