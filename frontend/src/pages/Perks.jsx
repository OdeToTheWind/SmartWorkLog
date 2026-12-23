import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");
const amt = (n, unit) => (unit === "credits" ? `${n} credits` : new Intl.NumberFormat(undefined, { style: "currency", currency: unit, maximumFractionDigits: 2 }).format(n));
const KINDS = { meal: "Meal", travel: "Travel", internet: "Internet", wellness: "Wellness", learning: "Learning", ai_credits: "AI credits", other: "Other" };
const sel = "w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700";

/** Perks and allowances (roadmap 4.1): your balances and claims; approvals; HR setup. */
export default function Perks() {
  const { user } = useAuth();
  const isHR = ["super_admin", "hr"].includes(user.role);
  const isApprover = isHR || user.role === "supervisor";
  const [me, setMe] = useState(null);
  const [claims, setClaims] = useState([]);
  const [inbox, setInbox] = useState([]);
  const [types, setTypes] = useState([]);
  const [balances, setBalances] = useState([]);
  const [claim, setClaim] = useState({ perk_id: "", amount: "", date: new Date().toISOString().slice(0, 10), note: "" });
  const [perk, setPerk] = useState({ name: "", kind: "meal", unit: "INR", monthly_amount: "", cap: "", carry_over: true, needs_receipt: false });

  const load = useCallback(() => {
    api.get("/perks/me").then(({ data }) => setMe(data)).catch(() => {});
    api.get("/perks/claims").then(({ data }) => setClaims(data)).catch(() => {});
    if (isApprover) api.get("/perks/claims", { params: { scope: "team", status: "pending" } }).then(({ data }) => setInbox(data.filter((c) => c.user_id !== user.id))).catch(() => {});
    if (isHR) {
      api.get("/perks/types").then(({ data }) => setTypes(data)).catch(() => {});
      api.get("/perks/balances").then(({ data }) => setBalances(data)).catch(() => {});
    }
  }, [isApprover, isHR, user.id]);
  useEffect(() => { load(); }, [load]);

  const submitClaim = async () => {
    try { await api.post("/perks/claims", { ...claim, amount: Number(claim.amount) }); toast.success("Claim sent for approval"); setClaim({ ...claim, amount: "", note: "" }); load(); }
    catch (e) { err(e); }
  };
  const decide = async (id, approve) => { try { await api.post(`/perks/claims/${id}/decide`, { approve }); load(); } catch (e) { err(e); } };
  const addPerk = async () => {
    try {
      await api.post("/perks/types", { ...perk, unit: perk.kind === "ai_credits" ? "credits" : perk.unit, monthly_amount: Number(perk.monthly_amount || 0), cap: perk.cap === "" ? null : Number(perk.cap) });
      toast.success("Perk added"); setPerk({ ...perk, name: "", monthly_amount: "", cap: "" }); load();
    } catch (e) { err(e); }
  };
  const accrue = async () => { try { const { data } = await api.post("/perks/accrue"); toast.success(`Credited ${data.credited} allowance(s) for this month`); load(); } catch (e) { err(e); } };
  const claimable = (me?.perks || []).filter((p) => p.perk.kind !== "ai_credits" && p.perk.active);

  return (
    <div className="space-y-6 max-w-5xl" data-testid="perks-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Perks & allowances</h1>
        <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Your monthly allowances, what's left, and your claims.</p>
      </div>
      <div className="grid sm:grid-cols-2 md:grid-cols-4 gap-3">
        {(me?.perks || []).map((p) => (
          <div key={p.perk.id} className="rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4" data-testid="perk-balance">
            <div className="text-xs text-slate-500 dark:text-zinc-400">{p.perk.name}</div>
            <div className="text-2xl font-semibold tabular-nums mt-1">{amt(p.balance, p.perk.unit)}</div>
            <div className="text-xs text-slate-500 dark:text-zinc-400 mt-1">{amt(p.perk.monthly_amount, p.perk.unit)} a month{p.perk.carry_over ? "" : " · resets monthly"}</div>
          </div>
        ))}
        {me && me.perks.length === 0 && <p className="text-sm text-slate-500 dark:text-zinc-400">No perks for you yet.</p>}
      </div>

      {claimable.length > 0 && (
        <Card>
          <CardHeader><CardTitle className="text-base">Make a claim</CardTitle></CardHeader>
          <CardContent className="grid sm:grid-cols-5 gap-2 items-end text-sm">
            <div><Label className="text-xs">Perk</Label>
              <select className={sel} value={claim.perk_id} onChange={(e) => setClaim({ ...claim, perk_id: e.target.value })} data-testid="claim-perk">
                <option value="">Choose…</option>
                {claimable.map((p) => <option key={p.perk.id} value={p.perk.id}>{p.perk.name}</option>)}
              </select></div>
            <div><Label className="text-xs">Amount</Label><Input type="number" min="0" value={claim.amount} onChange={(e) => setClaim({ ...claim, amount: e.target.value })} data-testid="claim-amount" /></div>
            <div><Label className="text-xs">Date</Label><Input type="date" value={claim.date} onChange={(e) => setClaim({ ...claim, date: e.target.value })} /></div>
            <div><Label className="text-xs">What for</Label><Input value={claim.note} onChange={(e) => setClaim({ ...claim, note: e.target.value })} data-testid="claim-note" /></div>
            <Button onClick={submitClaim} disabled={!claim.perk_id || !claim.amount || !claim.note.trim()} data-testid="claim-submit">Send claim</Button>
          </CardContent>
        </Card>
      )}

      {inbox.length > 0 && (
        <Card data-testid="claims-inbox">
          <CardHeader><CardTitle className="text-base">Claims waiting for you</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            {inbox.map((c) => (
              <div key={c.id} className="flex flex-wrap items-center gap-3 border-t border-slate-100 dark:border-zinc-800 pt-2">
                <span className="w-32 font-medium">{c.user_name}</span>
                <span className="flex-1">{c.perk_name}: {amt(c.amount, c.unit)} on {c.date} — {c.note}</span>
                <Button size="sm" onClick={() => decide(c.id, true)} data-testid="claim-approve">Approve</Button>
                <Button size="sm" variant="outline" onClick={() => decide(c.id, false)}>Reject</Button>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader><CardTitle className="text-base">My claims</CardTitle></CardHeader>
        <CardContent className="text-sm space-y-1">
          {claims.length === 0 && <p className="text-slate-500 dark:text-zinc-400">None yet.</p>}
          {claims.map((c) => <div key={c.id} className="flex gap-3"><span className="w-24">{c.date}</span><span className="flex-1">{c.perk_name} · {c.note}</span><span className="tabular-nums">{amt(c.amount, c.unit)}</span><span className="w-20 text-right">{c.status}</span></div>)}
        </CardContent>
      </Card>

      {isHR && (
        <Card data-testid="perk-setup">
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <CardTitle className="text-base">Perks (HR)</CardTitle>
            <Button size="sm" variant="outline" onClick={accrue} data-testid="perk-accrue">Credit this month now</Button>
          </CardHeader>
          <CardContent className="space-y-4 text-sm">
            <p className="text-slate-500 dark:text-zinc-400">Allowances are credited automatically on the 1st of each month. Crediting again in the same month changes nothing.</p>
            <div className="grid sm:grid-cols-6 gap-2 items-end">
              <div className="sm:col-span-2"><Label className="text-xs">Name</Label><Input value={perk.name} onChange={(e) => setPerk({ ...perk, name: e.target.value })} placeholder="Meal card" data-testid="perk-name" /></div>
              <div><Label className="text-xs">Kind</Label><select className={sel} value={perk.kind} onChange={(e) => setPerk({ ...perk, kind: e.target.value })}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
              {perk.kind !== "ai_credits" && <div><Label className="text-xs">Currency</Label><select className={sel} value={perk.unit} onChange={(e) => setPerk({ ...perk, unit: e.target.value })}>{["INR", "USD", "EUR", "GBP"].map((x) => <option key={x}>{x}</option>)}</select></div>}
              <div><Label className="text-xs">Per month</Label><Input type="number" value={perk.monthly_amount} onChange={(e) => setPerk({ ...perk, monthly_amount: e.target.value })} data-testid="perk-amount" /></div>
              <div><Label className="text-xs">Cap (optional)</Label><Input type="number" value={perk.cap} onChange={(e) => setPerk({ ...perk, cap: e.target.value })} /></div>
            </div>
            <div className="flex flex-wrap gap-4 items-center">
              <label className="flex items-center gap-2"><input type="checkbox" checked={perk.carry_over} onChange={(e) => setPerk({ ...perk, carry_over: e.target.checked })} /> Unused balance carries over</label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={perk.needs_receipt} onChange={(e) => setPerk({ ...perk, needs_receipt: e.target.checked })} /> Needs a receipt</label>
              <Button size="sm" onClick={addPerk} disabled={!perk.name.trim()} data-testid="perk-add">Add perk</Button>
            </div>
            {types.map((t) => <div key={t.id} className="border-t border-slate-100 dark:border-zinc-800 pt-1">{t.name} · {KINDS[t.kind]} · {amt(t.monthly_amount, t.unit)} a month{t.cap != null ? ` (cap ${amt(t.cap, t.unit)})` : ""}{t.carry_over ? "" : " · resets monthly"}</div>)}
            {balances.length > 0 && (
              <table className="w-full text-sm mt-2">
                <thead><tr className="text-left text-xs text-slate-500 dark:text-zinc-400"><th className="py-1">Person</th><th>Balances</th></tr></thead>
                <tbody>{balances.map((b) => <tr key={b.user_id} className="border-t border-slate-100 dark:border-zinc-800"><td className="py-1">{b.name}</td><td>{Object.entries(b.balances).map(([k, v]) => `${k}: ${v}`).join(" · ")}</td></tr>)}</tbody>
              </table>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
