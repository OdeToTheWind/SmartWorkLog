import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Textarea } from "../components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { SparkleIcon as Sparkle } from "@phosphor-icons/react";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");
const STATUS = { on_track: "On track", at_risk: "At risk", off_track: "Off track", done: "Done", dropped: "Dropped" };
const RSTATUS = { awaiting_self: "Self-review due", awaiting_manager: "With reviewer", submitted: "Reviewed", acknowledged: "Acknowledged" };

function Goals({ userId, canAdd }) {
  const [goals, setGoals] = useState([]);
  const [f, setF] = useState({ title: "", target: "", unit: "", due: "" });
  const [upd, setUpd] = useState({});
  const load = useCallback(() => api.get("/goals", { params: { user_id: userId } }).then(({ data }) => setGoals(data)).catch(() => {}), [userId]);
  useEffect(() => { load(); }, [load]);
  const add = async () => {
    try {
      await api.post("/goals", { title: f.title, user_id: userId, due: f.due || null, metric: f.target ? { unit: f.unit, start: 0, target: Number(f.target) } : null });
      setF({ title: "", target: "", unit: "", due: "" }); load();
    } catch (e) { err(e); }
  };
  const checkIn = async (g) => {
    const v = upd[g.id] || {};
    try {
      await api.post(`/goals/${g.id}/check-in`, g.metric ? { current: Number(v.value), note: v.note } : { progress: Number(v.value), note: v.note });
      setUpd({ ...upd, [g.id]: {} }); load();
    } catch (e) { err(e); }
  };
  return (
    <Card data-testid="goals">
      <CardHeader><CardTitle className="text-base">Goals</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-sm">
        {goals.length === 0 && <p className="text-slate-500 dark:text-zinc-400">No goals yet.</p>}
        {goals.map((g) => (
          <div key={g.id} className="border-t border-slate-100 dark:border-zinc-800 pt-2 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium flex-1">{g.title}</span>
              <span className="text-xs text-slate-500 dark:text-zinc-400">{STATUS[g.status]}{g.due ? ` · due ${g.due}` : ""}</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="flex-1 h-2 rounded-full bg-slate-100 dark:bg-zinc-800" role="progressbar" aria-valuenow={g.progress} aria-valuemin={0} aria-valuemax={100}>
                <div className="h-2 rounded-full bg-[#257de0] dark:bg-[#338ced]" style={{ width: `${g.progress}%` }} />
              </div>
              <span className="tabular-nums w-28 text-right">{g.metric ? `${g.current} / ${g.metric.target} ${g.metric.unit}` : `${g.progress}%`}</span>
            </div>
            {g.status !== "done" && (
              <div className="flex flex-wrap gap-2">
                <Input className="w-28" type="number" placeholder={g.metric ? "Now at" : "% done"} value={upd[g.id]?.value || ""} onChange={(e) => setUpd({ ...upd, [g.id]: { ...upd[g.id], value: e.target.value } })} data-testid="goal-value" />
                <Input className="flex-1 min-w-[160px]" placeholder="Note (optional)" value={upd[g.id]?.note || ""} onChange={(e) => setUpd({ ...upd, [g.id]: { ...upd[g.id], note: e.target.value } })} />
                <Button size="sm" variant="outline" onClick={() => checkIn(g)} disabled={!upd[g.id]?.value} data-testid="goal-checkin">Check in</Button>
              </div>
            )}
          </div>
        ))}
        {canAdd && (
          <div className="grid sm:grid-cols-5 gap-2 items-end border-t border-slate-100 dark:border-zinc-800 pt-3">
            <div className="sm:col-span-2"><Label className="text-xs">New goal</Label><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="Close 20 deals" data-testid="goal-title" /></div>
            <div><Label className="text-xs">Target (optional)</Label><div className="flex gap-1"><Input type="number" value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} /><Input value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} placeholder="unit" /></div></div>
            <div><Label className="text-xs">Due</Label><Input type="date" value={f.due} onChange={(e) => setF({ ...f, due: e.target.value })} /></div>
            <Button size="sm" onClick={add} disabled={f.title.trim().length < 3} data-testid="goal-add">Add goal</Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function ReviewForm({ r, side, onDone }) {
  const qs = r.cycle.questions.filter((q) => q[`for_${side}`]);
  const [answers, setAnswers] = useState({});
  const [rating, setRating] = useState(null);
  const [ev, setEv] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (side === "manager") api.get(`/reviews/${r.id}/evidence`).then(({ data }) => setEv(data)).catch(() => {}); }, [r.id, side]);
  const draft = async () => {
    setBusy(true);
    try { const { data } = await api.post(`/reviews/${r.id}/draft`); setAnswers({ ...data.suggestions, ...Object.fromEntries(Object.entries(answers).filter(([, v]) => v)) }); toast.message(data.note); }
    catch (e) { err(e); } finally { setBusy(false); }
  };
  const submit = async () => {
    try { await api.post(`/reviews/${r.id}/${side}`, { answers, ...(side === "manager" ? { rating } : {}) }); toast.success("Submitted"); onDone(); } catch (e) { err(e); }
  };
  return (
    <div className="space-y-3" data-testid={`review-form-${side}`}>
      {ev && (
        <div className="rounded-md bg-slate-50 dark:bg-zinc-800 p-3 text-xs space-y-1" data-testid="review-evidence">
          <div className="font-medium text-sm">From {ev.period.start} to {ev.period.end}</div>
          <div>{ev.hours_logged} h logged ({ev.billable_hours} billable) · {ev.tasks_finished} tasks finished · {ev.daily_updates} daily updates · {ev.blockers_reported} blockers · {ev.leave_days} leave days</div>
          {ev.goals.length > 0 && <div>Goals: {ev.goals.map((g) => `${g.title} (${g.progress}%)`).join("; ")}</div>}
          {r.self?.answers && <div className="pt-1">Their self-review: {Object.entries(r.self.answers).map(([k, v]) => `${r.cycle.questions.find((q) => q.key === k)?.label}: ${v}`).join(" · ")}</div>}
        </div>
      )}
      {qs.map((q) => (
        <div key={q.key}><Label>{q.label}</Label>
          <Textarea rows={3} value={answers[q.key] || ""} onChange={(e) => setAnswers({ ...answers, [q.key]: e.target.value })} data-testid={`answer-${q.key}`} /></div>
      ))}
      {side === "manager" && (
        <div className="flex flex-wrap gap-2 items-center text-sm" role="radiogroup" aria-label="Rating">
          {r.cycle.rating_labels.map((l, i) => (
            <button key={l} role="radio" aria-checked={rating === i + 1} onClick={() => setRating(i + 1)}
                    className={`border rounded-md px-2 py-1 ${rating === i + 1 ? "bg-slate-900 text-white dark:bg-white dark:text-zinc-900" : "dark:border-zinc-700"}`} data-testid={`rating-${i + 1}`}>{i + 1} · {l}</button>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        {side === "manager" && <Button variant="outline" size="sm" onClick={draft} disabled={busy} data-testid="review-draft"><Sparkle size={14} className="mr-1" />Suggest a draft</Button>}
        <Button size="sm" onClick={submit} disabled={!Object.values(answers).some((v) => v?.trim()) || (side === "manager" && !rating)} data-testid={`review-submit-${side}`}>Submit</Button>
      </div>
      {side === "manager" && <p className="text-xs text-slate-500 dark:text-zinc-400">The draft uses only the facts above. You write and choose the rating; nothing is sent until you submit.</p>}
    </div>
  );
}

function CycleAdmin({ onChange }) {
  const [cycles, setCycles] = useState([]);
  const y = new Date().getFullYear();
  const h2 = new Date().getMonth() >= 6;  // default to the half-year we're in
  const [f, setF] = useState({ name: "", period_start: h2 ? `${y}-07-01` : `${y}-01-01`, period_end: h2 ? `${y}-12-31` : `${y}-06-30`, self_due: "", manager_due: "", questions: "What went well?\nWhat could be better?\nGoals for next period" });
  const load = useCallback(() => api.get("/review-cycles").then(({ data }) => setCycles(data)).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  const create = async () => {
    try {
      await api.post("/review-cycles", { ...f, questions: f.questions.split("\n").map((l) => l.trim()).filter(Boolean).map((label, i) => ({ key: `q${i + 1}`, label })) });
      toast.success("Cycle created as a draft"); setF({ ...f, name: "" }); load();
    } catch (e) { err(e); }
  };
  const step = async (c, what) => { try { await api.post(`/review-cycles/${c.id}/${what}`); load(); onChange(); } catch (e) { err(e); } };
  return (
    <Card data-testid="cycle-admin">
      <CardHeader><CardTitle className="text-base">Review cycles (HR)</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-sm">
        {cycles.map((c) => (
          <div key={c.id} className="flex flex-wrap items-center gap-2 border-t border-slate-100 dark:border-zinc-800 pt-2">
            <span className="flex-1"><b>{c.name}</b> · {c.period_start} – {c.period_end} · {c.status}
              {c.progress && ` · ${Object.entries(c.progress).filter(([, n]) => n).map(([s, n]) => `${n} ${RSTATUS[s].toLowerCase()}`).join(", ")}`}</span>
            {c.status === "draft" && <Button size="sm" onClick={() => step(c, "launch")} data-testid="cycle-launch">Launch</Button>}
            {c.status === "open" && <Button size="sm" variant="outline" onClick={() => step(c, "release")} data-testid="cycle-release">Release reviews to people</Button>}
          </div>
        ))}
        <div className="grid sm:grid-cols-5 gap-2 items-end border-t border-slate-100 dark:border-zinc-800 pt-3">
          <div><Label className="text-xs">Name</Label><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder={`${h2 ? "H2" : "H1"} ${y}`} data-testid="cycle-name" /></div>
          <div><Label className="text-xs">Period from</Label><Input type="date" value={f.period_start} onChange={(e) => setF({ ...f, period_start: e.target.value })} /></div>
          <div><Label className="text-xs">to</Label><Input type="date" value={f.period_end} onChange={(e) => setF({ ...f, period_end: e.target.value })} /></div>
          <div><Label className="text-xs">Self-review due</Label><Input type="date" value={f.self_due} onChange={(e) => setF({ ...f, self_due: e.target.value })} data-testid="cycle-self-due" /></div>
          <div><Label className="text-xs">Manager review due</Label><Input type="date" value={f.manager_due} onChange={(e) => setF({ ...f, manager_due: e.target.value })} data-testid="cycle-manager-due" /></div>
        </div>
        <Textarea rows={3} value={f.questions} onChange={(e) => setF({ ...f, questions: e.target.value })} aria-label="Questions, one per line" />
        <Button size="sm" onClick={create} disabled={!f.name.trim() || !f.self_due || !f.manager_due} data-testid="cycle-create">Create cycle</Button>
      </CardContent>
    </Card>
  );
}

/** Goals and review cycles (roadmap 4.6). */
export default function Reviews() {
  const { user } = useAuth();
  const isHR = ["super_admin", "hr"].includes(user.role);
  const [reviews, setReviews] = useState([]);
  const [open, setOpen] = useState(null);
  const [people, setPeople] = useState([]);
  const [who, setWho] = useState(user.id);
  const load = useCallback(() => api.get("/reviews").then(({ data }) => setReviews(data)).catch(() => {}), []);
  useEffect(() => { load(); if (user.role !== "employee") api.get("/analytics/people").then(({ data }) => setPeople(data)).catch(() => {}); }, [load, user.role]);
  const ack = async (r) => { try { await api.post(`/reviews/${r.id}/acknowledge`, {}); load(); } catch (e) { err(e); } };
  const mine = reviews.filter((r) => r.user_id === user.id);
  const toWrite = reviews.filter((r) => r.user_id !== user.id && (r.reviewer_id === user.id || isHR));

  return (
    <div className="space-y-6 max-w-5xl" data-testid="reviews-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Goals & reviews</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Set goals, track them, and write reviews from the facts. Nobody is ranked.</p>
        </div>
        {people.length > 1 && (
          <select value={who} onChange={(e) => setWho(e.target.value)} className="border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700" data-testid="goals-person">
            {people.map((p) => <option key={p.id} value={p.id}>{p.id === user.id ? `${p.name} (me)` : p.name}</option>)}
          </select>
        )}
      </div>
      <Goals userId={who} canAdd />
      {mine.map((r) => (
        <Card key={r.id} data-testid="my-review">
          <CardHeader><CardTitle className="text-base">{r.cycle.name} — {RSTATUS[r.status]}</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-sm">
            {r.status === "awaiting_self" && r.cycle.status === "open" && <ReviewForm r={r} side="self" onDone={load} />}
            {r.manager && (
              <div className="space-y-2" data-testid="released-review">
                {Object.entries(r.manager.answers).map(([k, v]) => <div key={k}><div className="font-medium">{r.cycle.questions.find((q) => q.key === k)?.label}</div><p>{v}</p></div>)}
                <div>Rating: <b>{r.manager.rating} · {r.cycle.rating_labels[r.manager.rating - 1]}</b></div>
                {r.status === "submitted" && <Button size="sm" onClick={() => ack(r)} data-testid="review-ack">I've read it</Button>}
              </div>
            )}
            {!r.manager && r.status !== "awaiting_self" && <p className="text-slate-500 dark:text-zinc-400">Your reviewer's notes appear here when HR releases this cycle.</p>}
          </CardContent>
        </Card>
      ))}
      {toWrite.length > 0 && (
        <Card data-testid="reviews-to-write">
          <CardHeader><CardTitle className="text-base">Reviews you write</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            {toWrite.map((r) => (
              <div key={r.id} className="border-t border-slate-100 dark:border-zinc-800 pt-2">
                <div className="flex items-center gap-2">
                  <span className="flex-1"><b>{r.user_name}</b> · {r.cycle.name} · {RSTATUS[r.status]}</span>
                  {r.status === "awaiting_manager" && r.cycle.status === "open" && <Button size="sm" variant="outline" onClick={() => setOpen(open === r.id ? null : r.id)} data-testid="review-open">{open === r.id ? "Close" : "Write review"}</Button>}
                </div>
                {open === r.id && <div className="mt-3"><ReviewForm r={r} side="manager" onDone={() => { setOpen(null); load(); }} /></div>}
              </div>
            ))}
          </CardContent>
        </Card>
      )}
      {isHR && <CycleAdmin onChange={load} />}
    </div>
  );
}
