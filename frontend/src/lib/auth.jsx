import React, { createContext, useContext, useEffect, useState } from "react";
import { api } from "./api";
import { clearOutbox, queued } from "./offline";

const AuthCtx = createContext(null);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => {
    try { return JSON.parse(localStorage.getItem("worklog_user") || "null"); } catch { return null; }
  });
  const [loading, setLoading] = useState(false);

  const login = async (email, password) => {
    const { data } = await api.post("/auth/login", { email, password });
    localStorage.setItem("worklog_token", data.token);
    localStorage.setItem("worklog_user", JSON.stringify(data.user));
    setUser(data.user);
    return data.user;
  };

  const registerCompany = async (payload) => {
    const { data } = await api.post("/auth/register-company", payload);
    localStorage.setItem("worklog_token", data.token);
    localStorage.setItem("worklog_user", JSON.stringify(data.user));
    setUser(data.user);
    return data.user;
  };

  const logout = async () => {
    const waiting = queued().length;
    if (waiting && !window.confirm(`${waiting} item(s) saved offline have not synced yet. Sign out and discard them?`)) return;
    clearOutbox();
    localStorage.removeItem("worklog_token");
    localStorage.removeItem("worklog_user");
    setUser(null);
    // Drop anything the service worker cached so the next person on this device sees nothing
    try {
      if (window.caches) {
        const keys = await window.caches.keys();
        await Promise.all(keys.map((k) => window.caches.delete(k)));
      }
    } catch {}
    window.location.href = "/login";
  };

  const refresh = async () => {
    setLoading(true);
    try {
      const { data } = await api.get("/auth/me");
      setUser(data);
      localStorage.setItem("worklog_user", JSON.stringify(data));
    } catch {} finally { setLoading(false); }
  };

  const setSession = (token, nextUser) => {
    if (token) localStorage.setItem("worklog_token", token);
    if (nextUser) {
      localStorage.setItem("worklog_user", JSON.stringify(nextUser));
      setUser(nextUser);
    }
  };

  return (
    <AuthCtx.Provider value={{ user, login, logout, registerCompany, refresh, loading, setSession }}>
      {children}
    </AuthCtx.Provider>
  );
};

export const useAuth = () => useContext(AuthCtx);

export const ROLE_COLOR = {
  super_admin: "#0F172A",
  hr: "#16A34A",
  supervisor: "#4F46E5",
  developer: "#0D9488",
  team_member: "#2563EB",
  employee: "#7C3AED",
};
export const ROLE_LABEL = {
  super_admin: "Super Admin",
  hr: "HR Manager",
  supervisor: "Supervisor",
  developer: "Developer",
  team_member: "Team Member",
  employee: "Employee",
};

export const PRIORITY_COLOR = { critical: "#DC2626", high: "#D97706", medium: "#0284C7", low: "#64748B" };
