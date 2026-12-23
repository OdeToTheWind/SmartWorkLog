import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtMinutes } from "../lib/workspace";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { MODE_LABEL } from "../components/CheckInWidget";

const STATE = {
  in: ["Checked in", "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"],
  out: ["Checked out", "bg-slate-100 text-slate-700 dark:bg-zinc-800 dark:text-zinc-300"],
  not_in: ["Not in yet", "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"],
  on_leave: ["On leave", "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300"],
};
const time = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "–");

export default function Attendance() {
  const { user } = useAuth();
  const [me, setMe] = useState(null);
  const [board, setBoard] = useState(null);

  useEffect(() => {
    api.get("/attendance/me").then(({ data }) => setMe(data)).catch(() => {});
    api.get("/attendance/today").then(({ data }) => setBoard(data)).catch(() => setBoard(null));
  }, []);

  return (
    <div className="space-y-6 max-w-5xl" data-testid="attendance-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Attendance</h1>
        <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Check in and out from the sidebar, as office, remote, field or client site. Your location is only recorded when you choose to share it, and only to about 100 m.</p>
      </div>

      {board && (
        <Card data-testid="attendance-board">
          <CardHeader>
            <CardTitle className="text-base">Today · {board.date}</CardTitle>
            <div className="flex flex-wrap gap-2 text-xs mt-2">
              {Object.entries(board.counts).map(([k, n]) => <span key={k} className={`px-2 py-1 rounded-full ${STATE[k][1]}`}>{STATE[k][0]}: {n}</span>)}
              {Object.entries(board.modes).map(([m, n]) => <span key={m} className="px-2 py-1 rounded-full border dark:border-zinc-700">{MODE_LABEL[m]}: {n}</span>)}
            </div>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Person</th><th>Status</th><th>Mode</th><th>First in</th><th className="text-right">Today</th></tr></thead>
              <tbody>
                {board.people.filter((p) => p.id !== user.id).map((p) => (
                  <tr key={p.id} className="border-t border-slate-100 dark:border-zinc-800">
                    <td className="py-2">{p.name}</td>
                    <td><span className={`text-xs px-2 py-0.5 rounded-full ${STATE[p.state][1]}`}>{STATE[p.state][0]}</span></td>
                    <td>{p.mode ? MODE_LABEL[p.mode] : "–"}</td>
                    <td>{time(p.first_in)}</td>
                    <td className="text-right tabular-nums">{p.minutes ? fmtMinutes(p.minutes) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      {me && (
        <Card data-testid="attendance-me">
          <CardHeader><CardTitle className="text-base">My last 7 days · {fmtMinutes(me.total_minutes)}</CardTitle></CardHeader>
          <CardContent>
            {me.days.length === 0 ? <p className="text-sm text-slate-500 dark:text-zinc-400">No check-ins yet.</p> : (
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-2">Day</th><th>Mode</th><th>In</th><th>Out</th><th className="text-right">Time</th></tr></thead>
                <tbody>
                  {me.days.slice().reverse().map((d) => (
                    <tr key={d.date} className="border-t border-slate-100 dark:border-zinc-800">
                      <td className="py-2">{d.date}</td>
                      <td>{d.modes.map((m) => MODE_LABEL[m]).join(", ")}</td>
                      <td>{time(d.first_in)}</td>
                      <td>{d.open ? "still in" : time(d.last_out)}</td>
                      <td className="text-right tabular-nums">{fmtMinutes(d.minutes)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
