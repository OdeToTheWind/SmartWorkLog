import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { TimerIcon as Timer, StopIcon as Stop } from "@phosphor-icons/react";
import { toast } from "sonner";

const elapsed = (iso) => {
  const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
};

/** Sidebar widget: shows the running timer (any page) with a stop button. */
export default function TimerWidget() {
  const [running, setRunning] = useState(null);
  const [, tick] = useState(0);

  const load = useCallback(async () => {
    try { const { data } = await api.get("/time/running"); setRunning(data.running); } catch {}
  }, []);

  useEffect(() => {
    load();
    const poll = setInterval(load, 30000);
    const onChange = () => load();
    window.addEventListener("worklog:timer", onChange);
    return () => { clearInterval(poll); window.removeEventListener("worklog:timer", onChange); };
  }, [load]);

  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [running]);

  const stop = async () => {
    try {
      await api.post("/time/stop", {});
      setRunning(null);
      window.dispatchEvent(new Event("worklog:timer"));
      toast.success("Timer stopped");
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  if (!running) {
    return (
      <Link to="/worklog" className="flex items-center gap-2 px-3 py-2 text-xs text-slate-500 dark:text-zinc-400 hover:text-slate-900 dark:hover:text-zinc-100" data-testid="timer-idle">
        <Timer size={16} /> No timer running
      </Link>
    );
  }
  return (
    <div className="mx-1 mb-1 rounded-md border border-emerald-300 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-950/40 px-3 py-2 flex items-center gap-2" data-testid="timer-running">
      <Timer size={16} weight="fill" className="text-emerald-600 animate-pulse" />
      <div className="flex-1 min-w-0">
        <div className="font-mono text-sm tabular-nums">{elapsed(running.started_at)}</div>
        <div className="text-[11px] text-slate-600 dark:text-zinc-300 truncate">{running.task_title || "General work"}</div>
      </div>
      <button onClick={stop} title="Stop timer" className="p-1.5 rounded-md hover:bg-emerald-100 dark:hover:bg-emerald-900" data-testid="timer-stop">
        <Stop size={16} weight="fill" className="text-emerald-700 dark:text-emerald-300" />
      </button>
    </div>
  );
}
