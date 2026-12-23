import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { SignInIcon as CheckIn, SignOutIcon as CheckOut, MapPinIcon as MapPin } from "@phosphor-icons/react";

export const MODE_LABEL = { office: "Office", remote: "Remote", field: "Field", client_site: "Client site" };

const getLocation = () =>
  new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject(new Error("Location is not available on this device")); return; }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy }),
      () => reject(new Error("Location permission was not given")),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
    );
  });

/** Check in / out with a work mode (roadmap 2.2). Location is only sent when the person ticks the box. */
export default function CheckInWidget() {
  const [state, setState] = useState(null);
  const [mode, setMode] = useState("");
  const [share, setShare] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get("/attendance/me", { params: { start: new Date().toISOString().slice(0, 10) } });
      if (!data?.policy) { setState(null); return; }
      setState(data);
      setMode((m) => m || data.policy.work_modes[0]);
      if (data.policy.location_at_checkin === "required") setShare(true);
    } catch { setState(null); }
  }, []);
  useEffect(() => { load(); }, [load]);
  if (!state) return null;

  const rule = state.policy.location_at_checkin;
  const checkIn = async () => {
    setBusy(true);
    try {
      const body = { mode };
      if (rule !== "off" && share) {
        try { body.location = await getLocation(); body.consent = true; }
        catch (e) { if (rule === "required") throw e; toast.message(`${e.message} — checking in without it`); }
      }
      await api.post("/attendance/check-in", body);
      toast.success(`Checked in · ${MODE_LABEL[mode]}`);
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || e.message || "Failed"); } finally { setBusy(false); }
  };
  const checkOut = async () => {
    setBusy(true);
    try { await api.post("/attendance/check-out", {}); toast.success("Checked out"); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); } finally { setBusy(false); }
  };

  return (
    <div className="mb-2 rounded-md border border-slate-200 dark:border-zinc-800 p-2 text-xs space-y-2" data-testid="checkin-widget">
      {state.open ? (
        <div className="flex items-center gap-2">
          <span className="w-2 h-2 rounded-full bg-emerald-500" />
          <span className="flex-1 truncate">
            {MODE_LABEL[state.open.mode]} since {new Date(state.open.check_in_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </span>
          <button onClick={checkOut} disabled={busy} className="flex items-center gap-1 text-red-600 hover:underline" data-testid="checkout-btn">
            <CheckOut size={14} /> Out
          </button>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-1">
            <select value={mode} onChange={(e) => setMode(e.target.value)} className="flex-1 bg-transparent border rounded px-1 py-1 dark:border-zinc-700" data-testid="checkin-mode" aria-label="Work mode">
              {state.policy.work_modes.map((m) => <option key={m} value={m}>{MODE_LABEL[m]}</option>)}
            </select>
            <button onClick={checkIn} disabled={busy} className="flex items-center gap-1 px-2 py-1 rounded bg-slate-900 text-white dark:bg-zinc-100 dark:text-zinc-900" data-testid="checkin-btn">
              <CheckIn size={14} /> In
            </button>
          </div>
          {rule !== "off" && (
            <label className="flex items-center gap-1 text-slate-500 dark:text-zinc-400">
              <input type="checkbox" checked={share} disabled={rule === "required"} onChange={(e) => setShare(e.target.checked)} data-testid="checkin-share" />
              <MapPin size={12} /> {rule === "required" ? "Location needed by your policy (stored to ~100 m)" : "Share my location (~100 m)"}
            </label>
          )}
        </>
      )}
    </div>
  );
}
