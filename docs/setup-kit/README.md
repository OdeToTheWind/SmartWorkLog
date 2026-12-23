# One-day setup service kit (roadmap 1.5)

Everything needed to take a client company from signed order to live in one working day. Sell it as the one-time *Setup & training* package (₹15,000–₹50,000 / $300–$800 depending on size).

## Before the day (send to the client 3+ days ahead)
- [ ] Signed order / subscription started (Workspace → Billing) or trial extended (`python manage.py extend-trial <company_id> --days 14`).
- [ ] Client fills [`people.csv`](./people.csv) — one row per person. `role` is one of `super_admin, hr, supervisor, developer, team_member, employee`. `supervisor_email` must be someone in the same file. Leave `password` out: temporary passwords are generated and shown once.
- [ ] Client fills [`leave-types.csv`](./leave-types.csv) and [`leave-holidays.csv`](./leave-holidays.csv) — HR imports both on the **Leave** page (Leave setup → CSV buttons). Set each person's or team's `holiday_region` in Workspace → Team & person policies if holidays differ by office.
- [ ] Client names an owner (Super Admin), an HR lead and a pilot team.
- [ ] Client shares the **Employee Data Notice** (`/legal/consent`) with staff, adapted with their name and HR contact — they are the Data Fiduciary for their employees' data.
- [ ] If they want Telegram: each person adds their `@username` in *History → Telegram*, then sends `/start` to the bot.

## The day
| Time | Step | Who |
|---|---|---|
| 0:00 | Create the workspace (or use theirs), set plan & seats, fill *Invoice details* (GSTIN) | You + owner |
| 0:20 | Workspace settings: workday hours, overload threshold, auto-timer, autopilot | You + HR |
| 0:30 | *People → Bulk import* `people.csv`; download the temporary-password sheet and hand it to HR only | You |
| 0:50 | Check reporting lines on *People*; fix any "supervisor not found" rows | You + HR |
| 1:00 | Manager training (60 min): dashboard, tasks & priority escalation, approvals queue, Autopilot, timesheets | Managers |
| 2:00 | Staff training (30 min, recorded): daily update, timer, Jarvis (⌘/Ctrl-J), Telegram, leave | Everyone |
| 2:30 | Pilot: each person submits one update and starts one timer; fix problems live | Pilot team |
| End of day | Hand-over: this checklist ticked, recording link, support email, first check-in booked for day 7 | Owner |

## After
- Day 7 check-in: adoption (updates per day, timers used), autopilot findings, questions.
- Day 30: review plan/seats; offer add-ons (branding, integrations).

## Hand-over note template
> Your Smart WorkLog workspace **{company}** is live with {n} people in {teams} teams. Owner: {owner}. HR: {hr}.
> Daily updates are due by {time}. Managers approve AI suggestions in **Autopilot**. Support: {support email}, reply within one working day.
> Next check-in: {date}.
