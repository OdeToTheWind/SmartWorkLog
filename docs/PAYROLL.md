# Payroll export

Business and Enterprise. HR → **Payroll** works out each person's month from what is already in Smart WorkLog and
exports it for your payroll software. It doesn't calculate pay; it gives payroll the days and hours.

## How each number is worked out
| Column | Meaning |
|---|---|
| Working days | Days in the month minus the person's weekly off days and company holidays |
| Present | Working days with a check-in. If your company doesn't use check-in, every working day without leave counts as present ("presence assumed") |
| Paid / unpaid leave | Approved leave on working days, by leave type; a type is unpaid when its policy says so |
| Absent | Working days with neither a check-in nor approved leave (only when check-in is in use) |
| Not yet joined | Working days before the person's account was created; they aren't counted as absent or LOP |
| LOP | Unpaid leave days, plus absent days (untick that in **Settings** at the bottom of the Payroll page) |
| Paid days | Days employed in the month minus LOP |
| OT hours | Check-in time beyond the person's workday (can be switched off in Settings) |
| Shifts / night shifts | Published roster shifts (Roster) |
| Reimbursements | Perk claims approved in the month, by currency (Perks) |

People who joined after the month ended are left out. Deactivated people are included for the months they worked.

## Running a month
1. Open the month — it's a **draft** and updates as records change. Fix missing check-ins or leave first.
2. **Employee codes**: upload a CSV `email,employee_code` once (People's codes must be unique). Keka and greytHR
   exports are refused until everyone has a code.
3. **Finalise** (from a week before month end): the numbers are frozen, exports stop saying `_DRAFT`, and the page
   shows if records changed afterwards. Only the Super Admin can **reopen** a finalised month. Both are audited.

## Formats
| Button | What it is |
|---|---|
| CSV | Every column above, for any payroll tool or a spreadsheet |
| Keka | `Employee Number, Employee Name, Total Days, Present Days, Paid Leave, LOP Days, Overtime Hours` |
| greytHR | `Employee No, Employee Name, Month, LOP Days, Present Days, Overtime Hours` |
| Tally XML | Attendance vouchers per employee (Present, Absent, Overtime). Set the attendance/production type names to match your Tally company in the Payroll page's Settings; employee names must match Tally's employee ledger names |

**Check before the first run.** Keka, greytHR and Tally let each company change its import template. Before the first
real payroll, download one export, import it into a test period in the customer's payroll software and adjust the
column names (or ask us to) — the columns above are the vendors' common defaults, not a guarantee.

## API
`GET /api/payroll/{YYYY-MM}`, `POST /api/payroll/{month}/finalise`, `POST /api/payroll/{month}/reopen`,
`GET /api/payroll/{month}/export?fmt=csv|keka|greythr|tally`, `PUT /api/payroll/codes`, `GET|PUT /api/payroll/settings`.
