import React from "react";
import { Link } from "react-router-dom";

/** Public page for the Play Store "delete account" link (roadmap 4.7). */
export default function AccountDeletion() {
  return (
    <div className="min-h-screen bg-slate-50 dark:bg-zinc-950 p-6">
      <div className="max-w-2xl mx-auto space-y-4 text-slate-700 dark:text-zinc-300" data-testid="account-deletion-page">
        <h1 className="text-3xl font-bold tracking-tight text-slate-900 dark:text-white">Deleting your account</h1>
        <p>Your account belongs to your employer's workspace, so deletion goes through them.</p>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-white">If you can sign in</h2>
        <p>Open <b>History → Delete my account</b> and press <b>Ask to delete</b>. Your HR team is notified straight away and deletes
          your account and data within 30 days, or tells you which records the law requires them to keep (for example payroll).</p>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-white">If you can't sign in</h2>
        <p>Ask your employer's HR team. If you ran your own (solo) workspace, write to the address on our <Link className="underline" to="/legal/privacy">privacy page</Link> from the email on the account.</p>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-white">What is deleted</h2>
        <p>Your profile, daily updates, time entries, attendance, leave requests, goals and reviews, files you uploaded and links to Telegram or WhatsApp.
          Audit-log entries keep only that an action happened, without your details. Backups are overwritten within 30 days.</p>
        <p><Link className="underline" to="/login">Back to sign in</Link></p>
      </div>
    </div>
  );
}
