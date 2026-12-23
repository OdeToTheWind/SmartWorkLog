# Smart WorkLog — help guide

For people using a Smart WorkLog workspace. (Administrators: see also the [setup kit](./setup-kit/README.md).)

## Getting started
- **Sign in** with the email your HR team used and the temporary password they gave you. Change it straight away with the lock icon at the bottom of the sidebar.
- **Install it** on your phone: open the site in Chrome → menu → *Add to Home screen* (or use the Android app your company shares).
- **Language and theme**: the sidebar footer has the light/dark switch; your language is in your profile.

## Every day
1. **Start a timer** when you begin work: *Work Log → Start timer*, or move your task to *In progress* (the timer starts automatically if your company turned on auto-timer). The timer shows in the sidebar; click the square to stop.
2. **Write your daily update** before the deadline: *Daily Update*, in your own words — what you did, what's next, anything blocking you. The AI adds a one-line summary; you can also tick the tasks you finished.
3. Short on time? *Work Log → Draft from my activity* writes the update from your timers and task changes. Read it, edit it, then *Submit as daily update*.

## Tasks
- *Tasks* shows your work as a table, Kanban board or grid. Move cards between columns to change status.
- Marking a task **critical** asks for a reason and which of your other tasks can wait — so priorities stay honest.
- Attach screenshots or PDFs (up to 5 MB) to tasks or updates.

## Jarvis (AI assistant)
Press **Ctrl/⌘ + J** anywhere, or open *Jarvis*. Ask things like:
- "What's on my plate today?" · "Who is blocked?" · "How many hours did I log this week?"
- "Create a task to send the Sunrise invoice, high priority, due Friday" · "Log 2 hours on the payment SDK"

Jarvis never changes anything on its own: it shows a card with **Approve** / **Dismiss**. Nothing happens until you (or a manager, for things only they may do) approve. The microphone button lets you speak; the speaker button reads answers aloud.

## Telegram
Add your `@username` under *History → Telegram*, then send `/start` to your company's bot. After that:
`/tasks`, `/newtask …`, `/log 2h fixed login`, `/leave`, `/jarvis …`, `/pending`, `/approve <id>` — and any other message is saved as your daily update.

## Leave
*Leave → Request leave*, choose dates and a reason. Your supervisor or HR approves it; you get a notification either way.

## For managers
- **Dashboard**: today's updates, mood, blockers and critical tasks for your people.
- **Autopilot**: risks it found (overdue critical work, stale or blocked tasks, overload, missed updates) with suggested fixes. *Approve* runs the fix with your permissions; *Dismiss* hides the risk. The pending count shows on the sidebar.
- **Timesheets**: *Work Log* → pick a person and week → *CSV* or *Team CSV*.

## For HR and owners
- **People**: add people one by one or *Bulk import* a CSV (template in the dialog). Deactivated people stop counting as seats.
- **Workspace**: plan, usage, billing and invoices, automation settings (auto-timer, autopilot, workday length, overload threshold), audit-log export and (Enterprise) data retention.
- **Right to delete**: *People → Delete permanently* removes a person's data for good (typed confirmation; recorded in the audit log).

## Your data
You can see your own updates, tasks and time. Your manager sees your team's work; HR sees the company's. Burnout-risk notes are visible only to managers and HR. To get a copy of your data, correct it, or have it deleted, ask your HR team — see the [Employee Data Notice](/legal/consent).

## Troubleshooting
- **"Read-only" banner**: your workspace's trial or subscription needs attention — tell your admin. You can still view and export.
- **Signed out unexpectedly**: your password or email was changed, or your account was deactivated. Sign in again or ask HR.
- **Telegram not replying**: check your username on the History page and send `/start` again.

## Attendance (check in / out)
Use the box at the bottom of the sidebar: pick how you're working today (office, remote, field, client site) and press **In**; press **Out** when you finish. Switching mode checks you out and in again. If your company asks for location, you'll see a tick box — your location is stored only to about 100 m and only HR can see it. **Attendance** shows your last 7 days; managers also see who is in today.

## Working offline
No signal? Keep going. Time you add and daily updates you write are saved on your device and sent automatically when you're back online (a yellow bar shows how many are waiting). Signing out discards anything not yet sent, after asking you.

## Projects, billable time and weekly timesheets
Pick a project when you start a timer or add time; tasks that belong to a project pass it on automatically. At the end of the week press **Submit week** on the Work Log page. Your approver approves it (the week is then locked) or sends it back with a note. Managers approve under **Projects**, keep clients and projects there, and download the billable report.

## Leave balances and holidays
The Leave page shows what you have left of each leave type and the next holidays for your office. Weekend days and holidays inside your dates are not counted. HR sets up leave types and holidays under **Leave → Leave setup** (or imports the setup-kit CSVs), can add or remove days for a person, and runs carry-forward at the start of the year (it also runs by itself in the first week of January).

## Team and person rules (HR)
**Workspace → Team & person policies**: change working hours, allowed work modes, location rule, weekly off days, holiday region, extra approvers and the monthly AI allowance for one team or one person. Empty fields follow the next level up.

## Analytics
Analytics shows your own last 8 weeks: hours logged and billable, time checked in, tasks finished, blockers and mood,
and where your time went by project, priority and work mode. Managers and HR can open their own people's analytics;
each view is recorded in the audit log. Nobody is ever ranked against anyone else. "Show table" gives the numbers.

## WhatsApp
History → WhatsApp → Link WhatsApp, then send the code shown from your phone. After that, message your daily update
or use `/tasks`, `/log 2h website`, `/in office`, `/out`. Approvers can use `/requests`, `/ok <code>` and `/no <code> reason`.

## Calendar
Connect your calendar under History → Calendar with its secret iCal link (Google: Settings → your calendar →
*Secret address in iCal format*; Outlook: Settings → Calendar → Shared calendars → Publish). Then on Work Log,
"From connected calendar" (or upload an .ics file) lists last week's meetings — tick the ones to log.

## Signing in with Google or Microsoft
If your company uses single sign-on, type your work email and press "Continue with Google / Microsoft".

## Custom fields, question templates and exports (HR)
Workspace → Custom fields adds fields to tasks, daily updates, time entries or people. Daily-update questions can be set
for everyone or per team. Export templates choose the columns of a CSV, including custom fields.

## Branding (owners)
Workspace → Branding sets your name, colour, logo and subdomain. Available with Enterprise or as an add-on.
