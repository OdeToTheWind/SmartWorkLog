import React, { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useWorkspace } from "../lib/workspace";
import { Button } from "../components/ui/button";
import { Textarea } from "../components/ui/textarea";
import ActionCard from "../components/ActionCard";
import { toast } from "sonner";
import {
  RobotIcon as Robot, PaperPlaneRightIcon as Send, MicrophoneIcon as Mic, MicrophoneSlashIcon as MicOff,
  SpeakerHighIcon as Speaker, SpeakerSlashIcon as SpeakerOff, TrashIcon as Trash,
} from "@phosphor-icons/react";

const STORE = "worklog_jarvis_chat";

/** Tiny formatter: keeps line breaks, renders *bold* and _italic_ from the assistant. */
function Rich({ text }) {
  return (
    <div className="whitespace-pre-wrap text-sm leading-relaxed">
      {text.split(/(\*[^*\n]+\*|_[^_\n]+_)/g).map((part, i) => {
        if (/^\*[^*]+\*$/.test(part)) return <strong key={i}>{part.slice(1, -1)}</strong>;
        if (/^_[^_]+_$/.test(part)) return <em key={i} className="text-slate-500 dark:text-zinc-400">{part.slice(1, -1)}</em>;
        return <React.Fragment key={i}>{part}</React.Fragment>;
      })}
    </div>
  );
}

const plain = (t) => t.replace(/[*_•]/g, "").replace(/\s+/g, " ").trim();

export default function Jarvis() {
  const { user } = useAuth();
  const { ws } = useWorkspace();
  const [msgs, setMsgs] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem(STORE) || "[]"); } catch { return []; }
  });
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [suggestions, setSuggestions] = useState([]);
  const [listening, setListening] = useState(false);
  const [speak, setSpeak] = useState(() => localStorage.getItem("worklog_jarvis_speak") === "1");
  const recRef = useRef(null);
  const endRef = useRef(null);

  const SpeechRec = typeof window !== "undefined" && (window.SpeechRecognition || window.webkitSpeechRecognition);

  useEffect(() => { api.get("/jarvis/suggestions").then(({ data }) => setSuggestions(data.suggestions)).catch(() => {}); }, []);
  useEffect(() => {
    sessionStorage.setItem(STORE, JSON.stringify(msgs.slice(-40)));
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);
  useEffect(() => { localStorage.setItem("worklog_jarvis_speak", speak ? "1" : "0"); }, [speak]);

  const say = (text) => {
    if (!speak || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(plain(text).slice(0, 600)));
  };

  const send = async (text) => {
    const message = (text ?? input).trim();
    if (!message || busy) return;
    setInput("");
    const history = msgs.filter((m) => m.role !== "error").slice(-10).map((m) => ({ role: m.role, text: m.text }));
    setMsgs((m) => [...m, { role: "user", text: message }]);
    setBusy(true);
    try {
      const { data } = await api.post("/jarvis/chat", { message, history });
      setMsgs((m) => [...m, { role: "assistant", text: data.reply, proposals: data.proposals, mode: data.mode }]);
      say(data.reply);
    } catch (e) {
      setMsgs((m) => [...m, { role: "error", text: e?.response?.data?.detail || "Jarvis is unavailable right now." }]);
    } finally { setBusy(false); }
  };

  const toggleMic = () => {
    if (!SpeechRec) { toast.error("Voice input isn't supported in this browser (try Chrome or Edge)."); return; }
    if (listening) { recRef.current?.stop(); return; }
    const rec = new SpeechRec();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    rec.onresult = (ev) => {
      const t = Array.from(ev.results).map((r) => r[0].transcript).join("");
      setInput(t);
      if (ev.results[ev.results.length - 1].isFinal) { rec.stop(); send(t); }
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    rec.start();
  };

  return (
    <div className="max-w-3xl flex flex-col h-[calc(100vh-9rem)]" data-testid="jarvis-page">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-full ai-gradient flex items-center justify-center text-white"><Robot size={22} weight="fill" /></div>
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Jarvis</h1>
            <div className="text-xs text-slate-500 dark:text-zinc-400">
              Your AI chief-of-staff · suggestions run only when you approve · <kbd className="px-1 border rounded">Ctrl/⌘ J</kbd>
              {ws && !ws.ai_enabled && <> · basic mode (no AI key configured)</>}
            </div>
          </div>
        </div>
        <div className="flex gap-1">
          <Button variant="ghost" size="sm" onClick={() => setSpeak((s) => !s)} title={speak ? "Voice replies on" : "Voice replies off"} data-testid="jarvis-speak">
            {speak ? <Speaker size={18} /> : <SpeakerOff size={18} />}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setMsgs([])} title="Clear conversation"><Trash size={18} /></Button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto space-y-4 pr-1">
        {msgs.length === 0 && (
          <div className="bg-white dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 rounded-xl p-6">
            <div className="text-lg font-semibold">Hi {user.name?.split(" ")[0]} 👋</div>
            <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">
              Ask about your work, your team or your time — or tell me what to do. I'll draft it and you approve.
            </p>
            <div className="flex flex-wrap gap-2 mt-4">
              {suggestions.map((s) => (
                <button key={s} onClick={() => send(s)} className="text-xs px-3 py-1.5 rounded-full border border-slate-200 dark:border-zinc-700 hover:bg-slate-100 dark:hover:bg-zinc-800" data-testid="jarvis-suggestion">{s}</button>
              ))}
              {["create task Prepare weekly report for me high", "log 30 min on weekly report"].map((s) => (
                <button key={s} onClick={() => setInput(s)} className="text-xs px-3 py-1.5 rounded-full border border-dashed border-slate-300 dark:border-zinc-700 hover:bg-slate-100 dark:hover:bg-zinc-800">{s}</button>
              ))}
            </div>
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div className={`max-w-[85%] rounded-2xl px-4 py-3 ${m.role === "user" ? "bg-slate-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              : m.role === "error" ? "bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300 border border-red-200 dark:border-red-900"
              : "bg-white dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800"}`}>
              <Rich text={m.text} />
              {m.proposals?.length > 0 && (
                <div className="mt-3 space-y-2">
                  {m.proposals.map((p) => <ActionCard key={p.id} action={p} compact />)}
                </div>
              )}
            </div>
          </div>
        ))}
        {busy && <div className="text-sm text-slate-500 dark:text-zinc-400 animate-pulse">Jarvis is thinking…</div>}
        <div ref={endRef} />
      </div>

      <form className="mt-4 flex gap-2 items-end" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <Textarea
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
          placeholder={listening ? "Listening…" : "Ask Jarvis… e.g. “what's blocking the team?”"}
          className="flex-1 resize-none"
          data-testid="jarvis-input"
          autoFocus
        />
        <Button type="button" variant={listening ? "default" : "outline"} onClick={toggleMic} title="Speak" data-testid="jarvis-mic" className={listening ? "animate-pulse" : ""}>
          {listening ? <MicOff size={18} /> : <Mic size={18} />}
        </Button>
        <Button type="submit" disabled={busy || !input.trim()} className="ai-gradient" data-testid="jarvis-send"><Send size={18} weight="fill" /></Button>
      </form>
    </div>
  );
}
