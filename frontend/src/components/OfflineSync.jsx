import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import { CloudSlashIcon as CloudSlash, ArrowsClockwiseIcon as Sync } from "@phosphor-icons/react";
import { flush, onQueueChange, queued } from "../lib/offline";

/** Shows when you are offline or have entries waiting, and sends them when the connection is back. */
export default function OfflineSync() {
  const [online, setOnline] = useState(navigator.onLine !== false);
  const [count, setCount] = useState(queued().length);

  useEffect(() => {
    const run = async () => {
      if (!queued().length) return;
      const { sent, failed } = await flush();
      if (sent) {
        toast.success(`Synced ${sent} item${sent > 1 ? "s" : ""} saved while offline`);
        window.dispatchEvent(new Event("worklog:timer"));
      }
      failed.forEach((f) => toast.error(`Could not sync an offline ${f.item.kind === "time" ? "time entry" : "update"}: ${f.error}`));
    };
    const up = () => { setOnline(true); run(); };
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    const off = onQueueChange(setCount);
    run();
    const t = setInterval(run, 60000);
    return () => { window.removeEventListener("online", up); window.removeEventListener("offline", down); off(); clearInterval(t); };
  }, []);

  if (online && !count) return null;
  return (
    <div className="mb-4 rounded-md border border-amber-300 bg-amber-50 dark:bg-amber-950/40 dark:border-amber-800 px-4 py-2 text-sm flex items-center gap-2" data-testid="offline-banner">
      {online ? <Sync size={16} /> : <CloudSlash size={16} />}
      <span className="flex-1">
        {online ? "Back online — sending" : "You're offline. Time and daily updates you add are saved on this device"}
        {count > 0 && ` · ${count} waiting to sync`}
      </span>
      {online && count > 0 && <button className="underline" onClick={() => flush()}>Sync now</button>}
    </div>
  );
}
