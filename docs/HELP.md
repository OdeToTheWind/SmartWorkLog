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
