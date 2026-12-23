import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useWorkspace } from "../lib/workspace";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";

const err = (e) => toast.error(e?.response?.data?.detail || "Failed");

/** Single sign-on (roadmap 3.4) — Super Admin. */
export function SsoSettings() {
  const [cfg, setCfg] = useState(null);
  const [domains, setDomains] = useState("");
  useEffect(() => {
    api.get("/sso/config").then(({ data }) => { setCfg(data); setDomains((data.domains || []).join(", ")); }).catch(() => {});
  }, []);
  if (!cfg) return null;
  const save = async (provider) => {
    try {
      const { data } = await api.put("/sso/config", { provider, domains: domains.split(/[,\s]+/).filter(Boolean), tenant_id: cfg.tenant_id || null, enforce: !!cfg.enforce });
      setCfg({ ...cfg, ...data }); toast.success(provider ? "Single sign-on saved" : "Single sign-on turned off");
    } catch (e) { err(e); }
  };
  return (
    <Card data-testid="sso-settings">
      <CardHeader>
        <CardTitle className="text-base">Single sign-on</CardTitle>
        <p className="text-sm text-slate-500 dark:text-zinc-400">People sign in with their company Google Workspace or Microsoft account. Only people you have added can sign in.</p>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {cfg.available_providers.length === 0 ? (
          <p className="text-slate-500 dark:text-zinc-400">Not available on this server yet (the operator adds Google / Microsoft app keys — docs/SSO.md).</p>
        ) : (
          <>
            <div className="grid sm:grid-cols-2 gap-3">
              <div><Label className="text-xs">Provider</Label>
                <select value={cfg.provider || ""} onChange={(e) => setCfg({ ...cfg, provider: e.target.value || null })} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700" data-testid="sso-provider">
                  <option value="">Off</option>
                  {cfg.available_providers.map((p) => <option key={p} value={p}>{p === "google" ? "Google Workspace" : "Microsoft Entra ID"}</option>)}
                </select></div>
              <div><Label className="text-xs">Email domain(s)</Label><Input value={domains} onChange={(e) => setDomains(e.target.value)} placeholder="acme.com" data-testid="sso-domains" /></div>
              {cfg.provider === "microsoft" && (
                <div className="sm:col-span-2"><Label className="text-xs">Directory (tenant) id</Label><Input value={cfg.tenant_id || ""} onChange={(e) => setCfg({ ...cfg, tenant_id: e.target.value })} placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" /></div>
              )}
            </div>
            <label className="flex items-center gap-2"><input type="checkbox" checked={!!cfg.enforce} onChange={(e) => setCfg({ ...cfg, enforce: e.target.checked })} /> Require SSO (passwords stop working for everyone except Super Admins)</label>
            <Button size="sm" onClick={() => save(cfg.provider)} data-testid="sso-save">Save</Button>
          </>
        )}
      </CardContent>
    </Card>
  );
}

const readDataUrl = (file) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(file); });

/** Branding add-on (roadmap 3.6) — Super Admin. */
export function BrandingSettings() {
  const { refresh } = useWorkspace();
  const [b, setB] = useState(null);
  const load = useCallback(() => api.get("/branding").then(({ data }) => setB(data)).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  if (!b) return null;
  const save = async () => {
    try {
      await api.put("/branding", { app_name: b.app_name || "", primary_color: b.primary_color || "", email_from_name: b.email_from_name || "",
                                   subdomain: b.subdomain || "", custom_domain: b.custom_domain || "" });
      toast.success("Branding saved"); load(); refresh();
    } catch (e) { err(e); }
  };
  const upload = async (file) => {
    if (!file) return;
    try { await api.put("/branding/logo", { data_base64: await readDataUrl(file) }); toast.success("Logo updated"); load(); refresh(); } catch (e) { err(e); }
  };
  return (
    <Card data-testid="branding-settings">
      <CardHeader>
        <CardTitle className="text-base">Branding</CardTitle>
        <p className="text-sm text-slate-500 dark:text-zinc-400">Your name, colour and logo in the app, on the sign-in page and on reports.{!b.enabled && " Included in Enterprise; available as an add-on on Team and Business — contact us to switch it on."}</p>
      </CardHeader>
      {b.enabled && (
        <CardContent className="space-y-3 text-sm">
          <div className="grid sm:grid-cols-2 gap-3">
            <div><Label className="text-xs">Name shown in the app</Label><Input value={b.app_name || ""} onChange={(e) => setB({ ...b, app_name: e.target.value })} data-testid="brand-name" /></div>
            <div><Label className="text-xs">Colour</Label>
              <div className="flex gap-2"><input type="color" value={b.primary_color || "#0f172a"} onChange={(e) => setB({ ...b, primary_color: e.target.value })} className="h-9 w-12 rounded border dark:border-zinc-700" aria-label="Brand colour" />
                <Input value={b.primary_color || ""} onChange={(e) => setB({ ...b, primary_color: e.target.value })} placeholder="#4F46E5" /></div></div>
            <div><Label className="text-xs">Sender name on report emails</Label><Input value={b.email_from_name || ""} onChange={(e) => setB({ ...b, email_from_name: e.target.value })} /></div>
            <div><Label className="text-xs">Subdomain{b.root_domain ? ` (.${b.root_domain})` : ""}</Label><Input value={b.subdomain || ""} onChange={(e) => setB({ ...b, subdomain: e.target.value })} placeholder="acme" /></div>
            <div><Label className="text-xs">Or your own domain (point a CNAME at us first)</Label><Input value={b.custom_domain || ""} onChange={(e) => setB({ ...b, custom_domain: e.target.value })} placeholder="work.acme.com" /></div>
            <div><Label className="text-xs">Logo (PNG, JPEG or WebP, ≤ 200 KB)</Label>
              <div className="flex items-center gap-2">
                {b.brand?.logo_url && <img src={b.brand.logo_url} alt="Current logo" className="h-9 max-w-[120px] object-contain" />}
                <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => upload(e.target.files[0])} data-testid="brand-logo" />
              </div></div>
          </div>
          <Button size="sm" onClick={save} data-testid="brand-save">Save branding</Button>
        </CardContent>
      )}
    </Card>
  );
}

const ENTITY_LABEL = { task: "Tasks", daily_update: "Daily updates", time_entry: "Time entries", person: "People" };

/** Custom fields + daily-update templates (roadmap 3.5) — HR. */
export function CustomizeSettings() {
  const { has } = useWorkspace();
  const [fields, setFields] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [teams, setTeams] = useState([]);
  const [f, setF] = useState({ entity: "task", key: "", label: "", type: "text", options: "" });
  const [tpl, setTpl] = useState({ name: "", team: "", questions: "What did you finish today?\nWhat's next?\nAnything blocking you?" });
  const load = useCallback(() => {
    api.get("/custom-fields").then(({ data }) => setFields(data)).catch(() => {});
    api.get("/report-templates").then(({ data }) => setTemplates(data)).catch(() => {});
    api.get("/teams").then(({ data }) => setTeams(data)).catch(() => {});
  }, []);
  useEffect(() => { if (has("custom_fields")) load(); }, [has, load]);
  if (!has("custom_fields")) return null;

  const addField = async () => {
    try {
      await api.post("/custom-fields", { ...f, options: f.options.split(",").map((x) => x.trim()).filter(Boolean) });
      toast.success("Field saved"); setF({ ...f, key: "", label: "", options: "" }); load();
    } catch (e) { err(e); }
  };
  const toggle = async (x) => { try { await api.post("/custom-fields", { ...x, active: !x.active }); load(); } catch (e) { err(e); } };
  const saveTpl = async () => {
    const questions = tpl.questions.split("\n").map((q) => q.trim()).filter(Boolean).map((label, i) => ({ key: `q${i + 1}`, label, required: i === 0 }));
    try {
      await api.post("/report-templates/daily-update", { name: tpl.name, questions, team_ids: tpl.team ? [tpl.team] : [] });
      toast.success("Template saved"); setTpl({ ...tpl, name: "" }); load();
    } catch (e) { err(e); }
  };
  const delTpl = async (id) => { await api.delete(`/report-templates/${id}`); load(); };

  return (
    <Card data-testid="customize-settings">
      <CardHeader><CardTitle className="text-base">Custom fields & daily-update templates</CardTitle></CardHeader>
      <CardContent className="space-y-5 text-sm">
        <div className="space-y-2">
          <div className="grid sm:grid-cols-6 gap-2 items-end">
            <div><Label className="text-xs">On</Label>
              <select value={f.entity} onChange={(e) => setF({ ...f, entity: e.target.value })} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
                {Object.entries(ENTITY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select></div>
            <div><Label className="text-xs">Label</Label><Input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value, key: f.key || "" })} placeholder="Cost centre" data-testid="cf-label" /></div>
            <div><Label className="text-xs">Key</Label><Input value={f.key} onChange={(e) => setF({ ...f, key: e.target.value })} placeholder={f.label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "cost_centre"} data-testid="cf-key" /></div>
            <div><Label className="text-xs">Type</Label>
              <select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })} className="w-full border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
                {["text", "number", "date", "checkbox", "select"].map((t) => <option key={t} value={t}>{t === "select" ? "pick-list" : t === "checkbox" ? "yes / no" : t}</option>)}
              </select></div>
            {f.type === "select" ? <div><Label className="text-xs">Options (comma-separated)</Label><Input value={f.options} onChange={(e) => setF({ ...f, options: e.target.value })} /></div> : <div />}
            <Button size="sm" onClick={() => addField()} disabled={!f.label.trim()} data-testid="cf-add"
                    onMouseDown={() => !f.key && setF((s) => ({ ...s, key: s.label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") }))}>Add field</Button>
          </div>
          {fields.map((x) => (
            <div key={x.id} className={`flex items-center gap-2 border-t border-slate-100 dark:border-zinc-800 py-1 ${x.active ? "" : "opacity-50"}`}>
              <span className="w-28 text-slate-500 dark:text-zinc-400">{ENTITY_LABEL[x.entity]}</span>
              <span className="flex-1">{x.label} <code className="text-xs">{x.key}</code> · {x.type}{x.options?.length ? ` (${x.options.join(", ")})` : ""}</span>
              <button className="text-xs underline" onClick={() => toggle(x)}>{x.active ? "Hide" : "Show"}</button>
            </div>
          ))}
        </div>
        <div className="space-y-2">
          <div className="label-eyebrow">Daily-update questions</div>
          <div className="grid sm:grid-cols-3 gap-2">
            <Input value={tpl.name} onChange={(e) => setTpl({ ...tpl, name: e.target.value })} placeholder="Template name" data-testid="tpl-name" />
            <select value={tpl.team} onChange={(e) => setTpl({ ...tpl, team: e.target.value })} className="border rounded-md px-2 py-2 bg-transparent dark:border-zinc-700">
              <option value="">Everyone (company default)</option>
              {teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
            <Button size="sm" onClick={saveTpl} disabled={!tpl.name.trim()} data-testid="tpl-save">Save template</Button>
          </div>
          <textarea value={tpl.questions} onChange={(e) => setTpl({ ...tpl, questions: e.target.value })} rows={3} className="w-full border rounded-md p-2 bg-transparent dark:border-zinc-700" aria-label="One question per line" />
          {templates.filter((t) => t.kind === "daily_update").map((t) => (
            <div key={t.id} className="flex items-center gap-2 border-t border-slate-100 dark:border-zinc-800 py-1">
              <span className="flex-1">{t.name} — {t.team_ids.length ? teams.filter((x) => t.team_ids.includes(x.id)).map((x) => x.name).join(", ") : "everyone"} · {t.questions.length} questions</span>
              <button className="text-xs underline" onClick={() => delTpl(t.id)}>Delete</button>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
