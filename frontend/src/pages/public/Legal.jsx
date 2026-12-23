import React from "react";
import { Link, Navigate, useParams } from "react-router-dom";
import PublicLayout from "./PublicLayout";
import { LEGAL_DOCS, LEGAL_ORDER } from "../../content/legal";
import { SITE } from "../../lib/site";

const fill = (t) => t
  .replace(/\{product\}/g, SITE.product).replace(/\{entity\}/g, SITE.entity).replace(/\{address\}/g, SITE.address)
  .replace(/\{jurisdiction\}/g, SITE.jurisdiction).replace(/\{courts\}/g, SITE.courts)
  .replace(/\{grievanceOfficer\}/g, SITE.grievanceOfficer)
  .replace(/\{contact\}/g, SITE.contactEmail ? `Write to ${SITE.contactEmail}.` : "Contact us through the email address on our website.");

export default function Legal() {
  const { doc } = useParams();
  const d = LEGAL_DOCS[doc];
  if (!d) return <Navigate to="/legal/terms" replace />;
  return (
    <PublicLayout>
      <div className="max-w-6xl mx-auto px-4 py-12 grid md:grid-cols-[200px_1fr] gap-10">
        <nav className="text-sm space-y-2">
          {LEGAL_ORDER.map((k) => <Link key={k} to={`/legal/${k}`} className={`block ${k === doc ? "font-semibold" : "text-slate-500 dark:text-zinc-400 hover:underline"}`}>{LEGAL_DOCS[k].title}</Link>)}
        </nav>
        <article className="max-w-3xl" data-testid={`legal-${doc}`}>
          {!SITE.legalReviewed && (
            <div className="mb-6 rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-950/40 dark:border-amber-900 px-4 py-3 text-sm text-amber-900 dark:text-amber-200">
              Draft template — not yet reviewed by a lawyer. Bracketed text must be completed before launch.
            </div>
          )}
          <h1 className="text-3xl font-bold tracking-tight">{d.title}</h1>
          <p className="text-slate-600 dark:text-zinc-400 mt-2">{fill(d.summary)}</p>
          <p className="text-xs text-slate-500 mt-1">Effective {SITE.effectiveDate} · {SITE.entity}</p>
          {d.sections.map((s) => (
            <section key={s.h} className="mt-8">
              <h2 className="font-semibold text-lg">{s.h}</h2>
              {(s.p || []).map((t, i) => <p key={i} className="text-sm leading-6 text-slate-700 dark:text-zinc-300 mt-2">{fill(t)}</p>)}
              {s.list && <ul className="list-disc pl-5 mt-2 space-y-1 text-sm leading-6 text-slate-700 dark:text-zinc-300">{s.list.map((t, i) => <li key={i}>{fill(t)}</li>)}</ul>}
            </section>
          ))}
        </article>
      </div>
    </PublicLayout>
  );
}
