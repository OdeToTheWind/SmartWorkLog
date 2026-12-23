import React from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { useWorkspace } from "../lib/workspace";
import { WarningIcon as Warning, LockIcon as Lock, SparkleIcon as Sparkle } from "@phosphor-icons/react";

/** Trial countdown, payment problems and the read-only lock — shown above every signed-in page. */
export default function BillingBanner() {
  const { user } = useAuth();
  const { billing } = useWorkspace();
  const st = billing?.state;
  if (!billing?.enabled || !st) return null;
  const owner = ["super_admin", "hr"].includes(user?.role);
  const cta = owner ? <Link to="/workspace#billing" className="underline font-medium ml-1">Open billing</Link> : <span className="ml-1">Ask your admin to subscribe.</span>;

  if (st.locked) {
    return (
      <div data-testid="billing-banner-locked" className="mb-4 rounded-lg border border-red-300 bg-red-50 dark:bg-red-950/40 dark:border-red-900 px-4 py-3 text-sm text-red-800 dark:text-red-200 flex gap-2 items-start">
        <Lock size={18} className="mt-0.5 flex-shrink-0" />
        <div><b>Read-only.</b> {st.reason} You can still view and export your data.{cta}</div>
      </div>
    );
  }
  if (st.reason) {
    return (
      <div data-testid="billing-banner-warn" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-950/40 dark:border-amber-900 px-4 py-3 text-sm text-amber-900 dark:text-amber-200 flex gap-2 items-start">
        <Warning size={18} className="mt-0.5 flex-shrink-0" /><div>{st.reason}{cta}</div>
      </div>
    );
  }
  if (st.status === "trialing" && st.days_left !== null && st.days_left <= 7) {
    return (
      <div data-testid="billing-banner-trial" className="mb-4 rounded-lg border border-violet-200 bg-violet-50 dark:bg-violet-950/40 dark:border-violet-900 px-4 py-3 text-sm text-violet-900 dark:text-violet-200 flex gap-2 items-start">
        <Sparkle size={18} className="mt-0.5 flex-shrink-0" />
        <div>{st.days_left === 0 ? "Your free trial ends today." : `${st.days_left} day${st.days_left === 1 ? "" : "s"} left in your free trial.`}{cta}</div>
      </div>
    );
  }
  return null;
}
