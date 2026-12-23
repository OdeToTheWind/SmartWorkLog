# Billing setup (roadmap 1.1)

Billing is **off** until a payment provider is configured — then trials, checkout and the read-only lock switch on. Self-hosted / on-premise installs simply leave it off.

## How it behaves
- Every paid plan starts with a free trial (`TRIAL_DAYS`, default 14). Solo is free. Enterprise is not self-serve: set it with `python manage.py set-plan <company_id> enterprise --until 2027-12-31 --seats 400`.
- A Super Admin subscribes in **Workspace → Billing** (plan, monthly/yearly, seats, Razorpay or Stripe).
- The plan and seat count change **only** when the provider's signed webhook confirms payment. Each webhook event is processed once (retries are ignored).
- Seats bought cap how many active people the workspace can have; add seats any time (Razorpay in-app, Stripe via its portal).
- Payment failed → warning, then read-only after `BILLING_GRACE_DAYS` (default 7) past the period end. Cancelled → works until the paid period ends. Trial over → read-only. Read-only means writes answer HTTP 402; viewing, exporting and GDPR deletes still work.
- Invoices from webhooks are listed in Workspace → Billing (Stripe links to its hosted invoice; Razorpay emails its GST invoice).

## Prices
Per active person per month (from the sales plan; change in `backend/plans.py`): Team ₹149 / $3, Business ₹249 / $5; yearly = 10 months. Indian prices exclude 18% GST.

## Razorpay (India — INR, UPI, cards, GST invoices)
1. Razorpay Dashboard → *Subscriptions → Plans*: create four plans with the **per-person** amount (quantity = seats):
   Team monthly ₹149, Team yearly ₹1,490, Business monthly ₹249, Business yearly ₹2,490 (add GST in the plan or via your GST settings).
2. Settings → *GST details*: add your GSTIN so Razorpay issues GST invoices.
3. Settings → *Webhooks*: URL `https://<backend>/api/billing/webhook/razorpay`, a strong secret, events: `subscription.activated, subscription.charged, subscription.pending, subscription.halted, subscription.cancelled, subscription.completed, subscription.updated`.
4. Backend env:
   ```
   RAZORPAY_KEY_ID=rzp_live_...
   RAZORPAY_KEY_SECRET=...
   RAZORPAY_WEBHOOK_SECRET=...
   RAZORPAY_PLAN_TEAM_MONTHLY=plan_...
   RAZORPAY_PLAN_TEAM_YEARLY=plan_...
   RAZORPAY_PLAN_BUSINESS_MONTHLY=plan_...
   RAZORPAY_PLAN_BUSINESS_YEARLY=plan_...
   ```
Razorpay's website review needs public Terms, Privacy, Refund & Cancellation and contact pages — they are at `/legal/*` (fill `frontend/.env`).

## Stripe (outside India — USD cards)
1. Products → four recurring **per-unit** prices: Team $3 / $30 per year, Business $5 / $50 per year.
2. Developers → Webhooks: `https://<backend>/api/billing/webhook/stripe`, events `customer.subscription.created, customer.subscription.updated, customer.subscription.deleted, invoice.paid`.
3. Settings → Billing → Customer portal: allow quantity changes, card updates and cancellation.
4. Backend env: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_TEAM_MONTHLY`, `STRIPE_PRICE_TEAM_YEARLY`, `STRIPE_PRICE_BUSINESS_MONTHLY`, `STRIPE_PRICE_BUSINESS_YEARLY`, and `FRONTEND_URL` (where Stripe sends people back).

## Test before going live
Use test keys, subscribe from a trial workspace, and check: the plan changes only after the webhook, the invoice appears, seat cap applies, cancelling keeps access until the period end. `backend/tests/test_billing.py` covers the same rules with signed sample webhooks.
