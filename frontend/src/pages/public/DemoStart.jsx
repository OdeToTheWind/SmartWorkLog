import React, { useEffect, useRef, useState } from "react";
import { useNavigate, Link } from "react-router-dom";
import PublicLayout from "./PublicLayout";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";

/** Creates a throw-away sample workspace and signs the visitor in as its admin. */
export default function DemoStart() {
  const { setSession } = useAuth();
  const nav = useNavigate();
  const [error, setError] = useState(null);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    api.post("/demo/start")
      .then(({ data }) => { setSession(data.token, data.user); nav("/", { replace: true }); })
      .catch((e) => setError(e?.response?.data?.detail || "The demo could not be started."));
  }, [nav, setSession]);
  return (
    <PublicLayout>
      <div className="max-w-xl mx-auto px-4 py-24 text-center" data-testid="demo-start">
        {error ? (
          <><h1 className="text-2xl font-bold">Demo unavailable</h1><p className="text-slate-600 mt-2">{error}</p>
            <Link to="/login?tab=register" className="inline-block mt-6 underline">Start a free trial instead</Link></>
        ) : (
          <><div className="w-10 h-10 mx-auto rounded-full border-4 border-violet-200 border-t-violet-600 animate-spin" />
            <h1 className="text-2xl font-bold mt-6">Building your demo workspace…</h1>
            <p className="text-slate-600 dark:text-zinc-400 mt-2">A sample company with people, tasks, updates and two weeks of time logs. It is deleted after 24 hours.</p></>
        )}
      </div>
    </PublicLayout>
  );
}
