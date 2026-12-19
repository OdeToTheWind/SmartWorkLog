import React, { useState } from "react";
import { api } from "../lib/api";
import { useWorkspace } from "../lib/workspace";
import { Button } from "./ui/button";
import { toast } from "sonner";
import { CheckIcon as Check, XIcon as X, RobotIcon as Robot, BrainIcon as Brain } from "@phosphor-icons/react";

const STATUS_STYLE = {
  pending: "border-violet-300 dark:border-violet-700 bg-violet-50/60 dark:bg-violet-950/30",
  done: "border-emerald-300 dark:border-emerald-800 bg-emerald-50/60 dark:bg-emerald-950/30",
  failed: "border-red-300 dark:border-red-800 bg-red-50/60 dark:bg-red-950/30",
  rejected: "border-slate-200 dark:border-zinc-800 opacity-70",
  expired: "border-slate-200 dark:border-zinc-800 opacity-70",
};

/** A suggestion from Jarvis or the autopilot. Nothing happens until a person clicks Approve. */
export default function ActionCard({ action, onDecided, compact = false }) {
  const [a, setA] = useState(action);
  const [busy, setBusy] = useState(false);
  const { refreshPending } = useWorkspace();

  const decide = async (approve) => {
    setBusy(true);
    try {
      const { data } = await api.post(`/ai/actions/${a.id}/${approve ? "approve" : "reject"}`);
      setA(data);
      if (data.status === "done") toast.success("Done");
      else if (data.status === "failed") toast.error(data.result?.error || "Could not complete the action");
      else toast("Dismissed");
      onDecided && onDecided(data);
      refreshPending();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Failed");
    } finally { setBusy(false); }
  };

  const SourceIcon = a.source === "autopilot" ? Brain : Robot;
  return (
    <div className={`border rounded-lg p-3 ${STATUS_STYLE[a.status] || STATUS_STYLE.pending}`} data-testid={`action-${a.id}`}>
      <div className="flex items-start gap-2">
        <SourceIcon size={18} weight="fill" className="text-violet-600 dark:text-violet-400 mt-0.5 flex-shrink-0" />
        <div className="flex-1 min-w-0">
          <div className="text-sm font-medium">{a.summary}</div>
          {!compact && (
            <div className="text-xs text-slate-500 dark:text-zinc-400 mt-0.5">
              {a.source === "autopilot" ? "Suggested by Autopilot" : "Suggested by Jarvis"} · {new Date(a.created_at).toLocaleString()}
              {a.status !== "pending" && <> · <span className="font-medium">{a.status}</span></>}
              {a.status === "failed" && a.result?.error && <> — {a.result.error}</>}
            </div>
          )}
        </div>
      </div>
      {a.status === "pending" && (
        <div className="flex gap-2 mt-2 pl-7">
          <Button size="sm" onClick={() => decide(true)} disabled={busy} data-testid={`approve-${a.id}`}>
            <Check size={14} className="mr-1" /> Approve
          </Button>
          <Button size="sm" variant="outline" onClick={() => decide(false)} disabled={busy} data-testid={`reject-${a.id}`}>
            <X size={14} className="mr-1" /> Dismiss
          </Button>
        </div>
      )}
    </div>
  );
}
