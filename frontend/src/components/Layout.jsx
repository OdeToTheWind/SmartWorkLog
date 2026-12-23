import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth, ROLE_COLOR, ROLE_LABEL } from "../lib/auth";
import { useTheme } from "../lib/theme";
import {
  HouseIcon as House, ListChecksIcon as ListChecks, UsersIcon as Users, BellIcon as Bell, CalendarIcon as Calendar, ChartLineUpIcon as ChartLineUp,
  ClipboardTextIcon as ClipboardText, SignOutIcon as SignOut, ListIcon as List, XIcon as X, TrophyIcon as Trophy, ShieldCheckIcon as ShieldCheck, KanbanIcon as Kanban,
  LockKeyIcon as LockKey, EnvelopeSimpleIcon as Envelope, SunIcon as Sun, MoonIcon as Moon, DesktopIcon as Desktop,
  RobotIcon as Robot, TimerIcon as Timer, BrainIcon as Brain, BuildingsIcon as Buildings,
  IdentificationBadgeIcon as Badge, BriefcaseIcon as Briefcase, ChartBarIcon as ChartBar, CalendarDotsIcon as CalendarDots, TargetIcon as Target, GiftIcon as Gift, MoneyIcon as Money, HandshakeIcon as Handshake
} from "@phosphor-icons/react";
import { useWorkspace } from "../lib/workspace";
import TimerWidget from "./TimerWidget";
import ChangePasswordDialog from "./ChangePasswordDialog";
import ChangeEmailDialog from "./ChangeEmailDialog";
import ApkDownloadBanner from "./ApkDownloadBanner";
import OfflineSync from "./OfflineSync";
import CheckInWidget from "./CheckInWidget";

const NAV_BY_ROLE = {
  employee: [
    { to: "/", label: "Dashboard", icon: House },
    { to: "/tasks", label: "My Tasks", icon: ListChecks },
    { to: "/daily-update", label: "Daily Update", icon: ClipboardText },
    { to: "/history", label: "History", icon: ChartLineUp },
    { to: "/notifications", label: "Notifications", icon: Bell },
    { to: "/leave", label: "Leave", icon: Calendar },
  ],
  team_member: [
    { to: "/", label: "Team Board", icon: House },
    { to: "/tasks", label: "Shared Tasks", icon: ListChecks },
    { to: "/daily-update", label: "Daily Update", icon: ClipboardText },
    { to: "/history", label: "History", icon: ChartLineUp },
    { to: "/notifications", label: "Notifications", icon: Bell },
    { to: "/leave", label: "Leave", icon: Calendar },
  ],
  developer: [
    { to: "/", label: "Kanban", icon: Kanban },
    { to: "/tasks", label: "All Tasks", icon: ListChecks },
    { to: "/daily-update", label: "Daily Update", icon: ClipboardText },
    { to: "/history", label: "History", icon: ChartLineUp },
    { to: "/notifications", label: "Notifications", icon: Bell },
    { to: "/audit", label: "Audit", icon: ShieldCheck },
  ],
  supervisor: [
    { to: "/", label: "Team Overview", icon: House },
    { to: "/tasks", label: "Tasks", icon: ListChecks },
    { to: "/people", label: "Team", icon: Users },
    { to: "/leave", label: "Leave", icon: Calendar },
    { to: "/history", label: "History", icon: ChartLineUp },
    { to: "/audit", label: "Audit Log", icon: ShieldCheck },
    { to: "/notifications", label: "Notifications", icon: Bell },
  ],
  hr: [
    { to: "/", label: "Company Health", icon: ChartLineUp },
    { to: "/tasks", label: "All Tasks", icon: ListChecks },
    { to: "/people", label: "People", icon: Users },
    { to: "/leave", label: "Leave", icon: Calendar },
    { to: "/leaderboard", label: "Leaderboard", icon: Trophy },
    { to: "/history", label: "History", icon: House },
    { to: "/audit", label: "Audit Log", icon: ShieldCheck },
    { to: "/notifications", label: "Notifications", icon: Bell },
  ],
  super_admin: [
    { to: "/", label: "Overview", icon: ChartLineUp },
    { to: "/people", label: "People", icon: Users },
    { to: "/tasks", label: "Tasks", icon: ListChecks },
    { to: "/audit", label: "Audit Log", icon: ShieldCheck },
  ],
};

// AI + work-logging pages, added for every role (gated by the workspace plan)
const AI_NAV = [
  { to: "/jarvis", label: "Jarvis", icon: Robot, feature: "jarvis" },
  { to: "/worklog", label: "Work Log", icon: Timer, feature: "worklog" },
  { to: "/autopilot", label: "Autopilot", icon: Brain, feature: "autopilot", badge: true },
];
// Solo workspaces have no team management
const SOLO_HIDDEN = new Set(["/people", "/leave", "/leaderboard"]);

function navFor(role, plan, has, partner) {
  const base = (NAV_BY_ROLE[role] || []).filter((it) => plan !== "solo" || !SOLO_HIDDEN.has(it.to));
  const ai = AI_NAV.filter((it) => has(it.feature));
  const out = [base[0], ...ai, ...base.slice(1)].filter(Boolean);
  if (plan !== "solo") out.push({ to: "/attendance", label: "Attendance", icon: Badge });
  if (["super_admin", "hr", "supervisor"].includes(role) || plan === "solo") out.push({ to: "/projects", label: "Projects", icon: Briefcase });
  out.push({ to: "/analytics", label: "Analytics", icon: ChartBar });
  if (has("shifts")) out.push({ to: "/roster", label: "Roster", icon: CalendarDots });
  if (has("reviews")) out.push({ to: "/reviews", label: "Goals & Reviews", icon: Target });
  if (has("perks")) out.push({ to: "/perks", label: "Perks", icon: Gift });
  if (has("payroll_export") && ["super_admin", "hr"].includes(role)) out.push({ to: "/payroll", label: "Payroll", icon: Money });
  if (partner && ["super_admin", "hr"].includes(role)) out.push({ to: "/partner", label: "Clients", icon: Handshake });
  if (["super_admin", "hr"].includes(role)) out.push({ to: "/workspace", label: "Workspace", icon: Buildings });
  if (plan === "solo" && !out.some((it) => it.to === "/notifications")) out.push({ to: "/notifications", label: "Notifications", icon: Bell });
  return out;
}

export default function Layout({ children }) {
  const { user, logout } = useAuth();
  const { pref, cycle } = useTheme();
  const loc = useLocation();
  const [mobOpen, setMobOpen] = useState(false);
  const [pwOpen, setPwOpen] = useState(false);
  // Accounts made with a temporary password (e.g. by a white-label partner) must set their own first
  useEffect(() => { if (user?.must_change_password) setPwOpen(true); }, [user?.must_change_password]);
  const [emOpen, setEmOpen] = useState(false);
  const { plan, has, pending, ws } = useWorkspace();
  const brand = ws?.brand?.enabled ? ws.brand : null;
  const navigate = useNavigate();
  useEffect(() => {
    // Ctrl/⌘ + J opens Jarvis from anywhere
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); navigate("/jarvis"); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);
  if (!user) return null;
  const items = ws ? navFor(user.role, plan, has, ws.partner) : (NAV_BY_ROLE[user.role] || []);
  const roleColor = ROLE_COLOR[user.role] || "#0F172A";
  const ThemeIcon = pref === "dark" ? Moon : pref === "light" ? Sun : Desktop;
  const themeLabel = pref === "system" ? "Theme: System" : pref === "light" ? "Theme: Light" : "Theme: Dark";

  const Sidebar = (
    <aside className="w-64 fixed left-0 top-0 h-screen border-r border-slate-200 bg-white dark:bg-zinc-900 dark:border-zinc-800 z-40 flex flex-col">
      <div className="px-5 py-5 border-b border-slate-200 dark:border-zinc-800">
        <div className="flex items-center gap-2">
          {brand?.logo_url ? <img src={brand.logo_url} alt="" className="h-8 max-w-[64px] object-contain" />
            : <div className={`w-8 h-8 rounded-md flex items-center justify-center font-bold text-white ${brand?.primary_color ? "" : "ai-gradient-ring"}`}
                   style={brand?.primary_color ? { background: brand.primary_color } : undefined}>{(brand?.name || "W")[0]}</div>}
          <div>
            <div className="font-semibold text-sm tracking-tight" data-testid="brand-name-sidebar">{brand?.name || "Smart WorkLog"}</div>
            <div className="label-eyebrow">AI</div>
          </div>
        </div>
      </div>
      <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
        {items.map((it) => {
          const Active = loc.pathname === it.to;
          const Icon = it.icon;
          return (
            <Link
              key={it.to}
              to={it.to}
              data-testid={`nav-${it.label.toLowerCase().replace(/\s+/g, "-")}`}
              className={`sidebar-link ${Active ? "active" : ""}`}
              onClick={() => setMobOpen(false)}
            >
              <Icon size={18} weight={Active ? "fill" : "regular"} />
              <span className="flex-1">{it.label}</span>
              {it.badge && pending > 0 && (
                <span className="text-[10px] font-semibold min-w-[18px] h-[18px] px-1 rounded-full bg-violet-600 text-white flex items-center justify-center" data-testid="pending-badge">{pending}</span>
              )}
            </Link>
          );
        })}
      </nav>
      <div className="border-t border-slate-200 dark:border-zinc-800 p-3">
        {plan !== "solo" && <CheckInWidget />}
        {has("worklog") && <TimerWidget />}
        <div className="flex items-center gap-2 px-2 py-2">
          <div className="w-9 h-9 rounded-md flex items-center justify-center text-white font-semibold text-sm flex-shrink-0" style={{ background: roleColor }}>
            {user.name?.[0]?.toUpperCase()}
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-sm font-medium truncate">{user.name}</div>
            <div className="text-xs text-slate-500 dark:text-zinc-400 truncate">{ROLE_LABEL[user.role]}</div>
          </div>
        </div>
        <div className="grid grid-cols-4 gap-1 mt-1">
          <button
            data-testid="theme-toggle-btn"
            onClick={cycle}
            title={themeLabel}
            className="p-2 hover:bg-slate-100 dark:bg-zinc-800 dark:hover:bg-zinc-800 rounded-md text-slate-500 dark:text-zinc-400 flex items-center justify-center"
          >
            <ThemeIcon size={16} />
          </button>
          <button
            data-testid="change-email-btn"
            onClick={() => { setEmOpen(true); setMobOpen(false); }}
            title="Change email"
            className="p-2 hover:bg-slate-100 dark:bg-zinc-800 dark:hover:bg-zinc-800 rounded-md text-slate-500 dark:text-zinc-400 flex items-center justify-center"
          >
            <Envelope size={16} />
          </button>
          <button
            data-testid="change-password-btn"
            onClick={() => { setPwOpen(true); setMobOpen(false); }}
            title="Change password"
            className="p-2 hover:bg-slate-100 dark:bg-zinc-800 dark:hover:bg-zinc-800 rounded-md text-slate-500 dark:text-zinc-400 flex items-center justify-center"
          >
            <LockKey size={16} />
          </button>
          <button data-testid="logout-btn" onClick={logout} title="Sign out" className="p-2 hover:bg-slate-100 dark:bg-zinc-800 dark:hover:bg-zinc-800 rounded-md text-slate-500 dark:text-zinc-400 flex items-center justify-center">
            <SignOut size={16} />
          </button>
        </div>
      </div>
    </aside>
  );

  return (
    <div className="App min-h-screen bg-slate-50 dark:bg-zinc-950 dark:text-zinc-50">
      <div className="hidden lg:block">{Sidebar}</div>

      {/* Mobile header */}
      <header className="lg:hidden sticky top-0 bg-white dark:bg-zinc-900 border-b border-slate-200 dark:border-zinc-800 z-30 px-4 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <button data-testid="mobile-menu-toggle" onClick={() => setMobOpen(true)} className="p-1.5 -ml-1">
            <List size={22} />
          </button>
          <div className="font-semibold tracking-tight">Smart WorkLog</div>
        </div>
        <span className="role-pill" style={{ background: `${roleColor}15`, color: roleColor, border: `1px solid ${roleColor}30` }}>
          {ROLE_LABEL[user.role]}
        </span>
      </header>

      {mobOpen && (
        <div className="lg:hidden fixed inset-0 z-50 bg-black/50" onClick={() => setMobOpen(false)}>
          <div className="absolute left-0 top-0 h-full" onClick={(e) => e.stopPropagation()}>
            <div className="relative">
              {Sidebar}
              <button onClick={() => setMobOpen(false)} className="absolute right-2 top-2 p-2 z-50 bg-white dark:bg-zinc-900 dark:bg-zinc-800 dark:text-zinc-50 rounded-md border dark:border-zinc-700">
                <X size={18} />
              </button>
            </div>
          </div>
        </div>
      )}

      <main className="lg:ml-64 p-4 sm:p-8 min-h-screen">
        <OfflineSync />
        <div className="mb-4"><ApkDownloadBanner /></div>
        {children}
      </main>

      <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
      <ChangeEmailDialog open={emOpen} onOpenChange={setEmOpen} />
    </div>
  );
}
