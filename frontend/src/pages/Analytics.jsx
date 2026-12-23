import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { MODE_LABEL } from "../components/CheckInWidget";

// One series → one hue (categorical slot 1), stepped separately for dark mode. Text never wears the series colour.
const BAR = "bg-[#257de0] dark:bg-[#338ced]";
const weekLabel = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

function Tile({ label, value, sub, testid }) {
  return (
    <div className="rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4" data-testid={testid}>
      <div className="text-xs text-slate-500 dark:text-zinc-400">{label}</div>
      <div className="text-3xl font-semibold tabular-nums mt-1">{value}</div>
      {sub && <div className="text-xs text-slate-500 dark:text-zinc-400 mt-1">{sub}</div>}
    </div>
  );
}

function WeeklyHours({ weeks, expected }) {
  const [hover, setHover] = useState(null);
  const max = Math.max(expected, ...weeks.map((w) => w.hours), 1) * 1.1;
  const H = 180;
  return (
    <div className="relative" data-testid="hours-chart">
      <div className="relative flex items-end gap-[2px]" style={{ height: H }} role="img"
           aria-label={`Hours logged per week: ${weeks.map((w) => `${weekLabel(w.week)} ${w.hours} h`).join(", ")}`}>
        <div className="absolute left-0 right-0 border-t border-dashed border-slate-400 dark:border-zinc-500 pointer-events-none" style={{ bottom: (expected / max) * H }} />
        <span className="absolute right-0 text-[11px] text-slate-500 dark:text-zinc-400 pr-1" style={{ bottom: (expected / max) * H - 18 }}>expected {expected} h</span>
        {weeks.map((w, i) => (
          <div key={w.week} className="flex-1 h-full flex items-end justify-center cursor-default"
               onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
            <div className={`${BAR} w-full max-w-[36px] rounded-t-[4px] ${hover !== null && hover !== i ? "opacity-60" : ""}`}
                 style={{ height: Math.max(w.hours ? 2 : 0, (w.hours / max) * H) }} />
          </div>
        ))}
        {hover !== null && (
          // anchored so it never runs off either edge of the chart
          <div className={`absolute z-10 whitespace-nowrap rounded-md border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 shadow px-3 py-2 text-xs pointer-events-none ${
                 hover < weeks.length / 3 ? "" : hover >= (2 * weeks.length) / 3 ? "-translate-x-full" : "-translate-x-1/2"}`}
               style={{ left: `${((hover + (hover < weeks.length / 3 ? 0 : hover >= (2 * weeks.length) / 3 ? 1 : 0.5)) / weeks.length) * 100}%`,
                        bottom: Math.min(H - 70, (weeks[hover].hours / max) * H + 8) }}>
            <div className="font-medium">Week of {weekLabel(weeks[hover].week)}</div>
            <div>{weeks[hover].hours} h logged · {weeks[hover].billable_hours} h billable</div>
            <div>{weeks[hover].attendance_hours} h checked in · {weeks[hover].tasks_done} tasks done</div>
          </div>
        )}
      </div>
      <div className="flex gap-[2px] mt-1 border-t border-slate-200 dark:border-zinc-800 pt-1">
        {weeks.map((w) => <div key={w.week} className="flex-1 text-center text-[11px] text-slate-500 dark:text-zinc-400">{weekLabel(w.week)}</div>)}
      </div>
    </div>
  );
}

function Split({ title, rows, label = (x) => x }) {
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">{title}</CardTitle></CardHeader>
      <CardContent className="space-y-2 text-sm">
        {rows.length === 0 && <p className="text-slate-500 dark:text-zinc-400">Nothing recorded yet.</p>}
        {rows.slice(0, 6).map((r) => (
          <div key={r.name}>
            <div className="flex justify-between"><span className="truncate">{label(r.name)}</span><span className="tabular-nums text-slate-600 dark:text-zinc-300">{r.hours} h · {r.pct}%</span></div>
            <div className="h-2 rounded-full bg-slate-100 dark:bg-zinc-800 mt-1"><div className={`${BAR} h-2 rounded-full`} style={{ width: `${r.pct}%` }} /></div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

/** Per-person analytics (roadmap 3.1): your own trends; managers can open their own people. No rankings. */
export default function Analytics() {
  const { user } = useAuth();
  const [people, setPeople] = useState([]);
  const [who, setWho] = useState(user.id);
  const [data, setData] = useState(null);
  const [table, setTable] = useState(false);

  useEffect(() => { api.get("/analytics/people").then(({ data: d }) => setPeople(d)).catch(() => {}); }, []);
  useEffect(() => {
    setData(null);
    api.get("/analytics/person", { params: { user_id: who, weeks: 8 } }).then(({ data: d }) => setData(d)).catch(() => {});
  }, [who]);

  const cur = data?.weeks[data.weeks.length - 1];
  const prev = data?.weeks[data.weeks.length - 2];
  return (
    <div className="space-y-6 max-w-5xl" data-testid="analytics-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">{who === user.id ? "My analytics" : `Analytics · ${data?.user.name || ""}`}</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Your own trend over 8 weeks — never compared with anyone else.</p>
        </div>
        {people.length > 1 && (
          <select value={who} onChange={(e) => setWho(e.target.value)} className="border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700" data-testid="analytics-person">
            {people.map((p) => <option key={p.id} value={p.id}>{p.id === user.id ? `${p.name} (me)` : p.name}</option>)}
          </select>
        )}
      </div>
      {data && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Tile label="Hours this week" value={cur.hours} sub={`last week ${prev?.hours ?? 0} h · expected ${data.expected_weekly_hours} h`} testid="tile-hours" />
            <Tile label="Billable this week" value={`${cur.billable_hours} h`} sub={cur.hours ? `${Math.round((100 * cur.billable_hours) / cur.hours)}% of logged` : "—"} />
            <Tile label="Tasks finished" value={cur.tasks_done} sub={`last week ${prev?.tasks_done ?? 0}`} />
            <Tile label="Blocked tasks now" value={data.open_blocked_tasks} sub={`${cur.blockers} blocker(s) reported this week`} />
          </div>
          {data.observations.length > 0 && (
            <Card data-testid="analytics-notes"><CardContent className="pt-6 space-y-1 text-sm">
              {data.observations.map((o) => <p key={o}>• {o}</p>)}
            </CardContent></Card>
          )}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <CardTitle className="text-base">Hours logged per week</CardTitle>
              <button className="text-xs underline" onClick={() => setTable(!table)} data-testid="analytics-table-toggle">{table ? "Show chart" : "Show table"}</button>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              {table ? (
                <table className="w-full text-sm" data-testid="analytics-table">
                  <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Week of</th><th className="text-right">Logged h</th><th className="text-right">Billable h</th><th className="text-right">Checked-in h</th><th className="text-right">Tasks done</th><th className="text-right">Updates</th><th className="text-right">Blockers</th><th className="text-right">Mood</th></tr></thead>
                  <tbody>{data.weeks.map((w) => (
                    <tr key={w.week} className="border-t border-slate-100 dark:border-zinc-800 tabular-nums">
                      <td className="py-2">{w.week}</td><td className="text-right">{w.hours}</td><td className="text-right">{w.billable_hours}</td><td className="text-right">{w.attendance_hours}</td>
                      <td className="text-right">{w.tasks_done}</td><td className="text-right">{w.updates}</td><td className="text-right">{w.blockers}</td><td className="text-right">{w.mood ?? "–"}</td>
                    </tr>))}
                  </tbody>
                </table>
              ) : <WeeklyHours weeks={data.weeks} expected={data.expected_weekly_hours} />}
            </CardContent>
          </Card>
          <div className="grid md:grid-cols-3 gap-4">
            <Split title="Time by project" rows={data.focus.projects} />
            <Split title="Time by task priority" rows={data.focus.priority} />
            <Split title="Where you worked" rows={data.focus.work_mode} label={(m) => MODE_LABEL[m] || m} />
          </div>
        </>
      )}
    </div>
  );
}
