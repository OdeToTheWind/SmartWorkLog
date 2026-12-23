import React from "react";
import { Link, NavLink } from "react-router-dom";
import { useAuth } from "../../lib/auth";
import { SITE } from "../../lib/site";
import { LEGAL_DOCS, LEGAL_ORDER } from "../../content/legal";

/** Header + footer for the public marketing and legal pages (no sign-in needed). */
export default function PublicLayout({ children }) {
  const { user } = useAuth();
  const nav = "text-sm text-slate-600 hover:text-slate-900 dark:text-zinc-400 dark:hover:text-zinc-50";
  return (
    <div className="min-h-screen flex flex-col bg-white dark:bg-zinc-950 text-slate-900 dark:text-zinc-50">
      <header className="border-b border-slate-200 dark:border-zinc-800">
        <div className="max-w-6xl mx-auto px-4 h-16 flex items-center justify-between gap-4">
          <Link to="/welcome" className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-md flex items-center justify-center font-bold text-white ai-gradient">W</div>
            <span className="font-semibold tracking-tight">Smart WorkLog</span>
          </Link>
          <nav className="flex items-center gap-4 sm:gap-6">
            <NavLink to="/welcome" className={nav}>Product</NavLink>
            <NavLink to="/pricing" className={nav}>Pricing</NavLink>
            <NavLink to="/demo" className={`${nav} hidden sm:inline`}>Live demo</NavLink>
            {user
              ? <Link to="/" className="text-sm font-medium rounded-md bg-slate-900 text-white dark:bg-zinc-50 dark:text-zinc-900 px-3 py-1.5">Open app</Link>
              : <>
                  <Link to="/login" className={nav}>Sign in</Link>
                  <Link to="/login?tab=register" className="text-sm font-medium rounded-md bg-slate-900 text-white dark:bg-zinc-50 dark:text-zinc-900 px-3 py-1.5" data-testid="cta-header-trial">Start free</Link>
                </>}
          </nav>
        </div>
      </header>
      <main className="flex-1">{children}</main>
      <footer className="border-t border-slate-200 dark:border-zinc-800 text-sm text-slate-500 dark:text-zinc-400">
        <div className="max-w-6xl mx-auto px-4 py-8 flex flex-col sm:flex-row gap-4 justify-between">
          <div>© {new Date().getFullYear()} {SITE.entity}. {SITE.product}.</div>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {LEGAL_ORDER.map((k) => <Link key={k} to={`/legal/${k}`} className="hover:underline">{LEGAL_DOCS[k].title}</Link>)}
            {SITE.contactEmail && <a href={`mailto:${SITE.contactEmail}`} className="hover:underline">Contact</a>}
          </div>
        </div>
      </footer>
    </div>
  );
}
