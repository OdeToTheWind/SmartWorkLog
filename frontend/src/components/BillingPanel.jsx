import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useWorkspace } from "../lib/workspace";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";
import { toast } from "sonner";
import { CreditCardIcon as CreditCard, ReceiptIcon as Receipt } from "@phosphor-icons/react";

const STATUS_TEXT = {
  manual: "Billing is managed by hand on this server.",
  free: "Free plan.",
  trialing: "Free trial",
  trial_expired: "Trial ended",
  override: "Covered by your agreement",
  active: "Active",
  past_due: "Payment failed",
  cancelled: "Cancelled",
};

function loadRazorpay() {
  return new Promise((resolve, reject) => {
    if (window.Razorpay) return resolve(window.Razorpay);
    const s = document.createElement("script");
    s.src = "https://checkout.razorpay.com/v1/checkout.js";
    s.onload = () => resolve(window.Razorpay);
    s.onerror = () => reject(new Error("Could not load Razorpay"));
    document.body.appendChild(s);
  });
}

const money = (cur, v) => (cur === "INR" ? `₹${v.toLocaleString("en-IN")}` : `$${v}`);

/** Workspace → Billing. Plans change only after the payment provider confirms payment (webhook). */
export default function BillingPanel({ preselect, onPreselectUsed }) {
  const { user } = useAuth();
  const { billing: b, refresh } = useWorkspace();
  const owner = user.role === "super_admin";
  const [form, setForm] = useState({ plan: "team", interval: "monthly", seats: 1, provider: "razorpay" });
  const [details, setDetails] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!b?.providers) return;
    setForm((f) => ({ ...f, plan: ["team", "business"].includes(b.state?.plan) ? b.state.plan : f.plan,
      seats: Math.max(f.seats, b.active_users || 1), provider: b.providers.includes(f.provider) ? f.provider : b.providers[0] }));
    setDetails(b.details || {});
  }, [b]);
  useEffect(() => {
    if (preselect && ["team", "business"].includes(preselect)) {
      setForm((f) => ({ ...f, plan: preselect }));
      document.getElementById("billing")?.scrollIntoView({ behavior: "smooth" });
      onPreselectUsed?.();
    }
  }, [preselect, onPreselectUsed]);
  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("billing");
    if (q === "success") toast.success("Payment received — your plan updates in a moment.");
    if (q === "cancelled") toast("Checkout cancelled.");
  }, []);

  if (!b || !b.enabled || !b.providers) return null;
  const st = b.state;
  const sub = b.subscription || {};
  const hasSub = ["active", "past_due"].includes(sub.status);
  const currency = form.provider === "stripe" ? "USD" : "INR";
  const unit = b.prices?.[form.plan]?.[currency]?.[form.interval] ?? 0;
  const total = unit * (Number(form.seats) || 0);

  const subscribe = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/billing/checkout", { ...form, seats: Number(form.seats) });
      if (data.provider === "stripe") { window.location.href = data.url; return; }
      const Razorpay = await loadRazorpay();
      const rzp = new Razorpay({
        key: data.key_id, subscription_id: data.subscription_id, name: "Smart WorkLog AI",
        description: `${form.plan} plan · ${form.seats} seats · ${form.interval}`, prefill: data.prefill,
        notes: { workspace: data.name }, theme: { color: "#7c3aed" },
        handler: () => { toast.success("Payment received — your plan updates in a moment."); setTimeout(refresh, 4000); },
      });
      rzp.open();
    } catch (e) { toast.error(e?.response?.data?.detail || e.message || "Checkout failed"); }
    finally { setBusy(false); }
  };
  const act = async (path, body, msg) => {
    setBusy(true);
    try {
      const { data } = await api.post(path, body);
      if (data.url) { window.location.href = data.url; return; }
      toast.success(msg); setTimeout(refresh, 3000);
    } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
    finally { setBusy(false); }
  };
  const saveDetails = async () => {
    try { await api.patch("/billing/details", details); toast.success("Billing details saved"); refresh(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };

  return (
    <Card id="billing" data-testid="billing-panel">
      <CardHeader><CardTitle className="text-base flex items-center gap-2"><CreditCard size={18} /> Billing</CardTitle></CardHeader>
      <CardContent className="space-y-6">
        <div className="text-sm">
          <span className="font-medium">{STATUS_TEXT[hasSub ? sub.status : st.status] || st.status}</span>
          {st.status === "trialing" && <> · {st.days_left} days left (until {st.trial_ends_at?.slice(0, 10)})</>}
          {hasSub && <> · {sub.plan} · {sub.seats} seats · {sub.interval} via {sub.provider}{sub.current_period_end && <> · renews {sub.current_period_end.slice(0, 10)}</>}{sub.cancel_at_period_end && " (cancels at period end)"}</>}
          {st.reason && <div className="text-amber-700 dark:text-amber-300 mt-1">{st.reason}</div>}
        </div>

        {owner && !hasSub && (
          <div className="grid sm:grid-cols-5 gap-3 items-end" data-testid="billing-subscribe">
            <div><Label className="text-xs">Plan</Label>
              <select className="w-full h-9 rounded-md border px-2 text-sm bg-transparent dark:bg-zinc-800 dark:border-zinc-700" value={form.plan} onChange={(e) => setForm({ ...form, plan: e.target.value })}>
                <option value="team">Team (up to 25)</option><option value="business">Business (up to 250)</option>
              </select></div>
            <div><Label className="text-xs">Billing</Label>
              <select className="w-full h-9 rounded-md border px-2 text-sm bg-transparent dark:bg-zinc-800 dark:border-zinc-700" value={form.interval} onChange={(e) => setForm({ ...form, interval: e.target.value })}>
                <option value="monthly">Monthly</option><option value="yearly">Yearly (2 months free)</option>
              </select></div>
            <div><Label className="text-xs">Seats (min {b.active_users})</Label>
              <Input type="number" min={b.active_users} value={form.seats} onChange={(e) => setForm({ ...form, seats: e.target.value })} /></div>
            <div><Label className="text-xs">Pay with</Label>
              <select className="w-full h-9 rounded-md border px-2 text-sm bg-transparent dark:bg-zinc-800 dark:border-zinc-700" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                {b.providers.includes("razorpay") && <option value="razorpay">Razorpay — INR, UPI, cards (GST invoice)</option>}
                {b.providers.includes("stripe") && <option value="stripe">Card — USD (outside India)</option>}
              </select></div>
            <Button disabled={busy} onClick={subscribe} data-testid="billing-checkout">
              Subscribe · {money(currency, total)}{form.interval === "yearly" ? "/yr" : "/mo"}
            </Button>
            <p className="sm:col-span-5 text-xs text-slate-500 dark:text-zinc-400">
              {money(currency, b.prices?.[form.plan]?.[currency]?.monthly ?? 0)} per user per month{currency === "INR" && " + 18% GST"}. Your plan changes as soon as the payment is confirmed.
            </p>
          </div>
        )}

        {owner && hasSub && (
          <div className="flex flex-wrap gap-2 items-end">
            {sub.provider === "razorpay" ? (
              <>
                <div className="w-32"><Label className="text-xs">Seats</Label><Input type="number" min={b.active_users} value={form.seats} onChange={(e) => setForm({ ...form, seats: e.target.value })} /></div>
                <Button variant="outline" disabled={busy} onClick={() => act("/billing/seats", { seats: Number(form.seats) }, "Seat change requested")}>Change seats</Button>
                {!sub.cancel_at_period_end && <Button variant="outline" disabled={busy} onClick={() => window.confirm("Cancel at the end of the paid period?") && act("/billing/cancel", {}, "Subscription will end with this period")}>Cancel subscription</Button>}
              </>
            ) : (
              <Button variant="outline" disabled={busy} onClick={() => act("/billing/portal", {}, "")}>Manage seats, card & cancellation</Button>
            )}
          </div>
        )}

        <div>
          <div className="text-sm font-medium mb-2">Invoice details</div>
          <div className="grid sm:grid-cols-3 gap-3">
            {[["legal_name", "Legal name"], ["gstin", "GSTIN (India, optional)"], ["billing_email", "Billing email"], ["address", "Address"], ["state", "State"], ["country", "Country"]].map(([k, l]) => (
              <div key={k}><Label className="text-xs">{l}</Label><Input value={details[k] || ""} onChange={(e) => setDetails({ ...details, [k]: e.target.value })} data-testid={`billing-${k}`} /></div>
            ))}
          </div>
          <Button variant="outline" className="mt-3" onClick={saveDetails}>Save details</Button>
        </div>

        {b.invoices?.length > 0 && (
          <div>
            <div className="text-sm font-medium mb-2 flex items-center gap-1"><Receipt size={16} /> Invoices</div>
            <table className="w-full text-sm">
              <tbody>
                {b.invoices.map((i) => (
                  <tr key={i.id} className="border-t dark:border-zinc-800">
                    <td className="py-1.5">{i.paid_at?.slice(0, 10)}</td><td>{i.number}</td>
                    <td className="tabular-nums">{money(i.currency, i.amount)}</td>
                    <td className="text-right">{i.url ? <a className="underline" href={i.url} target="_blank" rel="noreferrer">View</a> : <span className="text-slate-500">In your {i.provider} email</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
