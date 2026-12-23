import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";

/** WhatsApp linking (roadmap 3.2) and calendar connection (roadmap 3.3). */
export default function Connections() {
  const [wa, setWa] = useState(null);
  const [code, setCode] = useState(null);
  const [cal, setCal] = useState(null);
  const [url, setUrl] = useState("");

  const load = () => {
    api.get("/whatsapp/status").then(({ data }) => setWa(data)).catch(() => {});
    api.get("/calendar/feed").then(({ data }) => setCal(data)).catch(() => {});
  };
  useEffect(load, []);

  const getCode = async () => {
    try { const { data } = await api.post("/whatsapp/link"); setCode(data); } catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const unlinkWa = async () => { await api.delete("/whatsapp/link"); setCode(null); load(); };
  const saveCal = async () => {
    try { await api.put("/calendar/feed", { url }); setUrl(""); toast.success("Calendar connected"); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Failed"); }
  };
  const removeCal = async () => { await api.delete("/calendar/feed"); load(); };

  return (
    <>
      <Card data-testid="whatsapp-card">
        <CardHeader><CardTitle className="text-base">WhatsApp{wa && !wa.live ? " (not switched on yet)" : ""}</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-sm">
          {wa?.linked ? (
            <div className="flex items-center gap-3">
              <span>Linked to the number ending <b>{wa.number_ending}</b>.</span>
              <Button size="sm" variant="outline" onClick={unlinkWa}>Unlink</Button>
            </div>
          ) : code ? (
            <div className="space-y-1" data-testid="whatsapp-code">
              <div>From your phone, send this message to {wa?.display_number ? <b>{wa.display_number}</b> : "the company WhatsApp number"}:</div>
              <div className="text-2xl font-mono tracking-widest">{code.send}</div>
              <div className="text-xs text-slate-500 dark:text-zinc-400">The code works for {code.expires_in_minutes} minutes. <button className="underline" onClick={load}>I've sent it</button></div>
            </div>
          ) : (
            <Button size="sm" onClick={getCode} data-testid="whatsapp-link-btn">Link WhatsApp</Button>
          )}
          <div className="text-xs text-slate-500 dark:text-zinc-400">Then just message your daily update, or try <code>/tasks</code>, <code>/log 2h website</code>, <code>/in office</code>, <code>/out</code>, <code>/requests</code>.</div>
        </CardContent>
      </Card>

      <Card data-testid="calendar-card">
        <CardHeader><CardTitle className="text-base">Calendar</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-sm">
          {cal?.connected ? (
            <div className="flex items-center gap-3"><span>Connected ({cal.host}). Import meetings from the Work Log page.</span><Button size="sm" variant="outline" onClick={removeCal}>Disconnect</Button></div>
          ) : (
            <>
              <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://calendar.google.com/calendar/ical/…/basic.ics" data-testid="calendar-url" />
              <Button size="sm" onClick={saveCal} disabled={!url.trim()} data-testid="calendar-save">Connect calendar</Button>
              <div className="text-xs text-slate-500 dark:text-zinc-400">
                Google: Settings → your calendar → <em>Secret address in iCal format</em>. Outlook: Settings → Calendar → Shared calendars → Publish a calendar → ICS link. Keep this link private.
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </>
  );
}
