import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "./api";
import { useAuth } from "./auth";

const WsCtx = createContext(null);

/** Workspace (plan, features, settings, usage) for the signed-in user's company. */
export const WorkspaceProvider = ({ children }) => {
  const { user } = useAuth();
  const [ws, setWs] = useState(null);
  const [pending, setPending] = useState(0);
  const [billing, setBilling] = useState(null);

  const refresh = useCallback(async () => {
    if (!user) { setWs(null); return; }
    try {
      const [w, b] = await Promise.all([api.get("/workspace"), api.get("/billing").catch(() => ({ data: null }))]);
      setWs(w.data);
      setBilling(b.data);
    } catch {}
  }, [user]);

  const refreshPending = useCallback(async () => {
    if (!user) return;
    try {
      const { data } = await api.get("/ai/actions", { params: { status: "pending" } });
      setPending(data.length);
    } catch {}
  }, [user]);

  useEffect(() => { refresh(); refreshPending(); }, [refresh, refreshPending]);
  useEffect(() => {
    if (!user) return undefined;
    const t = setInterval(refreshPending, 60000);
    return () => clearInterval(t);
  }, [user, refreshPending]);

  const has = (feature) => !!ws?.plan?.features?.includes(feature);
  const plan = ws?.plan?.key || "team";

  return (
    <WsCtx.Provider value={{ ws, billing, refresh, has, plan, pending, refreshPending }}>
      {children}
    </WsCtx.Provider>
  );
};

export const useWorkspace = () => useContext(WsCtx) || { ws: null, billing: null, has: () => false, plan: "team", pending: 0, refresh: () => {}, refreshPending: () => {} };

/** Download a CSV (or any file) from an authenticated endpoint. */
export async function downloadFile(path, params, filename) {
  const res = await api.get(path, { params, responseType: "blob" });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const fmtMinutes = (m) => {
  const mins = Math.round(m || 0);
  const h = Math.floor(mins / 60);
  return h ? `${h}h ${String(mins % 60).padStart(2, "0")}m` : `${mins}m`;
};
