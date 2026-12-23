import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { sendOrQueue } from "../lib/offline";
import { Button } from "../components/ui/button";
import { Textarea } from "../components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { Label } from "../components/ui/label";
import { toast } from "sonner";
import { SparkleIcon as Sparkle } from "@phosphor-icons/react";
import AttachmentUploader from "../components/AttachmentUploader";

export default function DailyUpdate() {
  const { user } = useAuth();
  const [text, setText] = useState("");
  const [mood, setMood] = useState(4);
  const [blocker, setBlocker] = useState("");
  const [busy, setBusy] = useState(false);
  const [aiReply, setAiReply] = useState("");
  // The company's daily-update questions (roadmap 3.5); free text when there are none
  const [tpl, setTpl] = useState(null);
  const [answers, setAnswers] = useState({});
  useEffect(() => { api.get("/report-templates/mine").then(({ data }) => setTpl(data.template)).catch(() => {}); }, []);

  const submit = async () => {
    const missing = tpl?.questions.find((q) => q.required && !(answers[q.key] || "").trim());
    if (missing) { toast.error(`Please answer: ${missing.label}`); return; }
    const message = tpl ? [...tpl.questions.filter((q) => (answers[q.key] || "").trim()).map((q) => `${q.label}\n${answers[q.key].trim()}`), text.trim()].filter(Boolean).join("\n\n") : text;
    if (message.trim().length < 5) { toast.error("Tell us more about your day"); return; }
    setBusy(true);
    try {
      const res = await sendOrQueue("update", { raw_message: message, mood_score: mood, blocker_text: blocker || null,
                                               answers: tpl ? answers : {}, date: new Date().toISOString().slice(0, 10) });
      if (res.queued) toast.success("You're offline — saved on this device, it will be sent when you're back online");
      else { setAiReply(res.data.ai_reply); toast.success("Update submitted"); }
      setText(""); setBlocker(""); setAnswers({});
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Failed");
    } finally { setBusy(false); }
  };
  return (
    <div className="max-w-2xl space-y-6" data-testid="daily-update-page">
      <h1 className="text-3xl font-bold tracking-tight">Daily update</h1>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">How was your day, {user.name?.split(" ")[0]}?</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {tpl?.questions.map((q) => (
            <div key={q.key}>
              <Label>{q.label}{q.required ? " *" : ""}</Label>
              <Textarea rows={2} value={answers[q.key] || ""} onChange={(e) => setAnswers({ ...answers, [q.key]: e.target.value })}
                        placeholder={q.hint || ""} data-testid={`du-q-${q.key}`} />
            </div>
          ))}
          <Textarea
            data-testid="du-text"
            rows={tpl ? 2 : 5}
            placeholder={tpl ? "Anything else? (optional)" : "Type freely — AI will parse mood, urgency and a summary."}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <div className="flex items-center gap-3">
            <Label className="text-xs">Mood</Label>
            {[1,2,3,4,5].map((n) => (
              <button key={n} data-testid={`du-mood-${n}`} onClick={() => setMood(n)} className={`w-9 h-9 rounded-md border text-sm ${mood === n ? "bg-slate-900 text-white border-slate-900" : "bg-white dark:bg-zinc-900 border-slate-200 dark:border-zinc-800"}`}>{n}</button>
            ))}
          </div>
          <div>
            <Label>Blocker (optional)</Label>
            <Textarea rows={2} value={blocker} onChange={(e) => setBlocker(e.target.value)} placeholder="What's blocking you?" data-testid="du-blocker" />
          </div>
          <AttachmentUploader dailyUpdateDate={new Date().toISOString().slice(0,10)} />
          <Button onClick={submit} disabled={busy} data-testid="du-submit" className="ai-gradient">
            <Sparkle size={16} weight="fill" className="mr-1" />
            {busy ? "Parsing..." : "Submit & AI parse"}
          </Button>
        </CardContent>
      </Card>
      {aiReply && (
        <Card>
          <CardHeader className="flex flex-row items-center gap-2">
            <Sparkle size={16} weight="fill" className="text-violet-500" />
            <CardTitle className="text-base">AI replied</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-slate-700 dark:text-zinc-200">{aiReply}</CardContent>
        </Card>
      )}
    </div>
  );
}
