# Development roadmap

Five phases, 29 items, from today's code to an enterprise-ready product in about 12 months (rough estimates for one developer). Source: the *SmartWorkLog: ready to sell?* plan. Work happens on the `magical_works` branch.

Status: ✅ done in code · 🟡 code ready, needs an owner step · ⏳ not started · 👤 owner-only (no code)

## Phase 0 — Make it safe to sell (weeks 0–2)
| # | Item | Depends on | Status |
|---|---|---|---|
| 0.1 | Rotate leaked keys | — | 👤 Checklist in [`SECURITY.md`](./SECURITY.md) |
| 0.2 | Make the repo private | — | 👤 GitHub → Settings → General → Danger zone → Change visibility |
| 0.3 | Owner credit and licence | — | ✅ Credit in README / DEPLOYMENT, proprietary [`LICENSE`](./LICENSE) |
| 0.4 | Own hosting | 0.1 | 🟡 `/api/health`, optional Sentry, backup + restore-drill scripts — see [`docs/OPERATIONS.md`](./docs/OPERATIONS.md); you pick the host and domain |

## Phase 1 — Paid launch (weeks 2–6)
| # | Item | Depends on | Status |
|---|---|---|---|
| 1.1 | Billing | 0.4 | 🟡 Razorpay + Stripe subscriptions, signed webhooks, free trial, seat caps, read-only lock, GST details, invoices — [`docs/BILLING.md`](./docs/BILLING.md); you create the provider accounts and plans |
| 1.2 | Legal pages | — | 🟡 Terms, Privacy (DPDP), DPA, Employee Data Notice, Refunds at `/legal/*`; consent at sign-up — needs your details in `frontend/.env` and a lawyer's review |
| 1.3 | Public site | 1.1, 1.2 | 🟡 Landing, pricing, free-trial sign-up, one-click demo workspace (sample data, auto-deleted); the 2-minute video is yours to record (`REACT_APP_DEMO_VIDEO_URL`) |
| 1.4 | Docs cleanup | 0.4 | ✅ [`docs/HELP.md`](./docs/HELP.md); README without production badge, seeded accounts or Emergent-only steps |
| 1.5 | Setup service kit | — | ✅ [`docs/setup-kit/`](./docs/setup-kit/README.md): one-day checklist, CSV templates, hand-over note; `manage.py` for trials and plans |

## Phase 2 — Core features for first customers (months 2–4)
| # | Item | Depends on | Status |
|---|---|---|---|
| 2.0 | Tidy the backend | 0.4 | ✅ `server.py` split into the `worklog/` package (same 90 routes, same order); `worker.py` runs jobs outside the web process; per-firing database lock for multi-server safety |
| 2.1 | Per-team and per-person policies | 2.0 | ✅ Company → team → person layers (`worklog/policies.py`): workday, overload, work modes, location rule, weekly off, holiday region, extra approvers, timesheet approval, auto-timer, AI allowance; editor in Workspace; leave and timesheet approval follow it |
| 2.2 | Work mode and attendance | 2.1 | ✅ Check in/out as office, remote, field or client site (sidebar); location only with consent, stored to ~100 m, never shown to supervisors; today board for managers; forgotten check-outs capped at the workday |
| 2.3 | Offline logging | — | ✅ App opens offline (service worker caches the app bundles); time entries and daily updates queue on the device and sync on reconnect; device-made ids make a double sync harmless; queue cleared on sign-out |
| 2.4 | Clients, projects, billable time | 2.1 | ✅ Clients, projects (rate, currency, budget), billable flag on entries (tasks pass their project to timers), weekly submit → approve / send back with week lock, billable report + CSV |
| 2.5 | Leave policies | 2.1 | ✅ Leave types (imports the setup-kit CSV), yearly balances, HR adjustments, carry-forward (scheduled in January, idempotent), holidays per region; weekly off days and holidays are not counted |
| 2.6 | Per-person AI allowance | 2.1, 1.1 | ✅ Monthly allowance per person = plan base × role factor, overridable per team or person; enforced alongside the company daily cap |

## Phase 3 — Growth and add-ons (months 4–7)
| # | Item | Depends on | Status |
|---|---|---|---|
| 3.1 | Per-person analytics | 2.2, 2.4 | ✅ Analytics page: hours, billable, check-in time, tasks, blockers, mood per week; time by project / priority / work mode; neutral notes; table view. Self, HR, or the person's approver only (audited); never ranked |
| 3.2 | WhatsApp | 2.0 | 🟡 Built: Meta Cloud API webhook (signed, deduplicated), number linking by code, same commands as Telegram plus `/requests`, `/ok`, `/no`, `/in`, `/out`. **Owner step:** WhatsApp Business account + number, then the 4 env vars (docs/WHATSAPP.md) |
| 3.3 | Calendar import | 2.4 | ✅ Google / Outlook secret ICS link or an .ics upload; recurring meetings expanded; tick meetings → time entries (with project), never logged twice |
| 3.4 | Single sign-on | 2.0 | 🟡 Built: Google Workspace and Microsoft Entra ID (OIDC + PKCE), per-company domain / tenant, optional "require SSO" (Super Admins keep password). **Owner step:** create the two OAuth apps and set their keys (docs/SSO.md) |
| 3.5 | Custom fields and report templates | 2.1 | ✅ Business+: up to 30 fields each on tasks, daily updates, time entries, people (text, number, date, yes/no, pick-list); daily-update question templates per team; CSV export templates with any columns incl. custom fields |
| 3.6 | Branding add-on | 1.1 | ✅ Enterprise, or add-on on Team / Business (`manage.py set-addon <company> branding on`): name, colour, logo, subdomain or own domain, branded sign-in page, weekly PDF and Make.com email payloads. **Owner step for subdomains:** wildcard DNS + `BRAND_ROOT_DOMAIN` (docs/BRANDING.md) |

## Phase 4 — Larger buyers (months 7–12)
| # | Item | Depends on | Status |
|---|---|---|---|
| 4.1 | Perks and allowances ledger | 2.6, 3.1 | ✅ Business+: perk types (meal, travel, internet, wellness, learning, AI credits…), monthly accrual with cap and carry-over, claims with receipts approved by the manager, ledger and balances, approved claims flow into payroll; AI credits cover Jarvis use past the plan's allowance |
| 4.2 | White-label edition | 3.6 | 🟡 Built: partner workspaces (`manage.py make-partner <company> --max-clients N`) create and run client workspaces that inherit their branding, with a usage CSV and no access to client data. **Owner step:** partner contract and pricing (₹2–4 lakh setup + ₹15–25k/mo) |
| 4.3 | Dedicated and on-premise package | 2.0, 0.4 | 🟡 Built and tested in Docker: `deploy/onprem/` (compose with MongoDB, API, worker, nginx), install / backup / restore / upgrade scripts, single-workspace lock. **Owner step:** finalise the maintenance contract (outline in docs/ONPREM.md) |
| 4.4 | Payroll export | 2.2, 2.4, 2.5 | 🟡 Built: monthly attendance, paid / unpaid leave, loss-of-pay, overtime, shifts and reimbursements per person; finalise and reopen; CSV, Keka, greytHR and Tally XML. **Owner step:** check each export against a real customer's import template before the first payroll run (docs/PAYROLL.md) |
| 4.5 | Shift rosters | 2.2 | ✅ Business+: shift templates (overnight too), weekly roster painted by managers, publish with notifications, my shifts, swaps (colleague accepts, manager approves), on-time / late / missed from check-ins in each person's timezone, night shifts counted for payroll |
| 4.6 | Goals and review cycles | 3.1 | ✅ Business+: personal goals with check-ins; review cycles launched by HR; self and manager reviews with the period's facts beside them, optional AI draft (suggestion only), ratings, release and acknowledgement; no ranking |
| 4.7 | Play Store app | 2.3 | 🟡 Ready to submit: `android/configure.sh` (address + package id), `android/assetlinks.sh`, in-app and public account deletion, listing and data-safety answers (docs/PLAY_STORE.md). **Owner step:** Play developer account, signing key, screenshots, submission |
