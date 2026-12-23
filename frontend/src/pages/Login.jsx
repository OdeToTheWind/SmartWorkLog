import React, { useEffect, useState } from "react";
import { useNavigate, Link, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
import ApkDownloadBanner from "../components/ApkDownloadBanner";
import { toast } from "sonner";

export default function Login() {
  const { login, registerCompany } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [adminName, setAdminName] = useState("");
  const [params] = useSearchParams();
  const [plan, setPlan] = useState(["solo", "team", "business", "enterprise"].includes(params.get("plan")) ? params.get("plan") : "team");
  const [loading, setLoading] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const [catalog, setCatalog] = useState(null);
  const [brand, setBrand] = useState(null);
  const [sso, setSso] = useState(null);
  useEffect(() => {
    api.get("/public/plans").then((r) => setCatalog(r.data)).catch(() => {});
    api.get("/public/branding", { params: { host: window.location.hostname } }).then((r) => r.data.branded && setBrand(r.data)).catch(() => {});
  }, []);
  // Does this email's company sign in with Google / Microsoft? Asked once the address looks complete.
  useEffect(() => {
    if (!/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(email)) { setSso(null); return; }
    const t = setTimeout(() => api.get("/sso/discover", { params: { email } }).then((r) => setSso(r.data.sso ? r.data : null)).catch(() => {}), 400);
    return () => clearTimeout(t);
  }, [email]);
  const startSso = async () => {
    try { const { data } = await api.get("/sso/start", { params: { email } }); window.location.assign(data.url); }
    catch (e) { toast.error(e?.response?.data?.detail || "Single sign-on failed"); }
  };
  const billed = !!catalog?.billing_enabled;

  const doLogin = async (e) => {
    e.preventDefault();
    setLoading(true);
    try {
      await login(email, password);
      toast.success("Welcome back!");
      nav("/");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Login failed");
    } finally { setLoading(false); }
  };

  const doRegister = async (e) => {
    e.preventDefault();
    setLoading(true);
    try {
      if (!agreed) { toast.error("Please accept the Terms and Privacy Policy"); setLoading(false); return; }
      await registerCompany({ company_name: companyName, admin_name: adminName, admin_email: email, admin_password: password, plan, accepted_terms: true });
      toast.success("Company created! You're signed in as Super Admin.");
      nav("/");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Registration failed");
    } finally { setLoading(false); }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-50 dark:bg-zinc-950 p-4">
      <div className="w-full max-w-md">
        <div className="mb-4"><ApkDownloadBanner /></div>
        <div className="text-center mb-8">
          <div className="inline-flex items-center gap-2 mb-3">
            {brand?.logo_url ? <img src={brand.logo_url} alt="" className="h-10 max-w-[140px] object-contain" />
              : <div className="w-10 h-10 rounded-md flex items-center justify-center font-bold text-white" style={{ background: brand?.primary_color || "#0F172A" }}>{(brand?.name || "W")[0]}</div>}
            <div className="text-left">
              <div className="font-semibold tracking-tight text-lg" data-testid="login-brand">{brand?.name || "Smart WorkLog"}</div>
              <div className="label-eyebrow">AI workforce</div>
            </div>
          </div>
          <h1 className="text-3xl sm:text-4xl font-bold tracking-tight">Welcome back</h1>
          <p className="text-slate-500 dark:text-zinc-400 mt-2 text-sm">Sign in to your account or create a new company.</p>
        </div>

        <Tabs defaultValue={params.get("tab") === "register" ? "register" : "login"} className="bg-white dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 rounded-xl p-6">
          <TabsList className="grid grid-cols-2 mb-6">
            <TabsTrigger value="login" data-testid="tab-login">Sign in</TabsTrigger>
            <TabsTrigger value="register" data-testid="tab-register">New company</TabsTrigger>
          </TabsList>

          <TabsContent value="login">
            <form onSubmit={doLogin} className="space-y-4">
              <div>
                <Label htmlFor="email">Email</Label>
                <Input id="email" data-testid="login-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </div>
              <div>
                <Label htmlFor="password">Password</Label>
                <Input id="password" data-testid="login-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
              </div>
              {sso && (
                <Button type="button" onClick={startSso} className="w-full" data-testid="login-sso">
                  Continue with {sso.provider === "google" ? "Google" : "Microsoft"}
                </Button>
              )}
              <Button type="submit" disabled={loading} variant={sso ? "outline" : "default"} className="w-full" data-testid="login-submit">
                {loading ? "Signing in..." : sso?.required ? "Admin sign-in with password" : sso ? "Sign in with password" : "Sign in"}
              </Button>
              {sso?.required && <p className="text-xs text-slate-500 dark:text-zinc-400 text-center">Your company signs in with {sso.provider === "google" ? "Google" : "Microsoft"}. Admins can still use their password.</p>}
            </form>
          </TabsContent>

          <TabsContent value="register">
            <form onSubmit={doRegister} className="space-y-4">
              <div>
                <Label htmlFor="company">{plan === "solo" ? "Workspace / business name" : "Company name"}</Label>
                <Input id="company" data-testid="register-company-name" value={companyName} onChange={(e) => setCompanyName(e.target.value)} required />
              </div>
              <div>
                <Label>Plan</Label>
                <div className="grid grid-cols-2 gap-2 mt-1" data-testid="register-plan">
                  {[["solo", "Solo", "Just me · free"], ["team", "Team", "Up to 25"], ["business", "Business", "Up to 250"], ["enterprise", "Enterprise", "Unlimited"]].filter(([k]) => !(billed && k === "enterprise")).map(([k, label, sub]) => (
                    <button type="button" key={k} onClick={() => setPlan(k)} data-testid={`register-plan-${k}`}
                      className={`text-left rounded-md border px-3 py-2 text-sm ${plan === k ? "border-violet-500 ring-2 ring-violet-200 dark:ring-violet-900" : "border-slate-200 dark:border-zinc-700"}`}>
                      <div className="font-medium">{label}</div><div className="text-xs text-slate-500 dark:text-zinc-400">{sub}</div>
                    </button>
                  ))}
                </div>
                {billed && plan !== "solo" && <div className="text-xs text-violet-700 dark:text-violet-300 mt-1">{catalog.trial_days}-day free trial · no card needed</div>}
              </div>
              <div>
                <Label htmlFor="adminName">Your name</Label>
                <Input id="adminName" data-testid="register-admin-name" value={adminName} onChange={(e) => setAdminName(e.target.value)} required />
              </div>
              <div>
                <Label htmlFor="remail">Email</Label>
                <Input id="remail" data-testid="register-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </div>
              <div>
                <Label htmlFor="rpassword">Password</Label>
                <Input id="rpassword" data-testid="register-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} />
              </div>
              <label className="flex items-start gap-2 text-xs text-slate-600 dark:text-zinc-400">
                <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} className="mt-0.5" data-testid="register-agree" />
                <span>I agree to the <Link to="/legal/terms" target="_blank" className="underline">Terms</Link>, <Link to="/legal/privacy" target="_blank" className="underline">Privacy Policy</Link> and <Link to="/legal/dpa" target="_blank" className="underline">Data Processing Agreement</Link> on behalf of my organisation.</span>
              </label>
              <Button type="submit" disabled={loading} className="w-full" data-testid="register-submit">
                {loading ? "Creating..." : "Create company & sign in"}
              </Button>
            </form>
          </TabsContent>
        </Tabs>
        <div className="text-center text-xs text-slate-500 dark:text-zinc-400 mt-4 space-x-3">
          <Link to="/welcome" className="underline">About</Link>
          <Link to="/pricing" className="underline">Pricing</Link>
          {catalog?.demo_enabled && <Link to="/demo" className="underline">Try the demo</Link>}
          <Link to="/legal/privacy" className="underline">Privacy</Link>
        </div>
      </div>
    </div>
  );
}
