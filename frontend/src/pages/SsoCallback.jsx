import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

/** Lands here after Google / Microsoft sign-in: the token arrives in the URL fragment (never sent to any server). */
export default function SsoCallback() {
  const { setSession } = useAuth();
  const nav = useNavigate();
  const [error, setError] = useState(null);
  useEffect(() => {
    const p = new URLSearchParams(window.location.hash.slice(1));
    window.history.replaceState(null, "", window.location.pathname);
    if (p.get("error")) { setError(p.get("error")); return; }
    const token = p.get("token");
    if (!token) { setError("The sign-in didn't finish. Please try again."); return; }
    localStorage.setItem("worklog_token", token);
    api.get("/auth/me").then(({ data }) => { setSession(token, data); nav("/", { replace: true }); })
      .catch(() => { localStorage.removeItem("worklog_token"); setError("That sign-in has expired. Please try again."); });
  }, [setSession, nav]);
  return (
    <div className="min-h-screen flex items-center justify-center p-6 text-center">
      {error ? (
        <div className="space-y-3" data-testid="sso-error">
          <h1 className="text-2xl font-semibold">Couldn't sign you in</h1>
          <p className="text-slate-600 dark:text-zinc-300">{error}</p>
          <Link to="/login" className="underline">Back to sign in</Link>
        </div>
      ) : <p className="text-slate-500">Signing you in…</p>}
    </div>
  );
}
