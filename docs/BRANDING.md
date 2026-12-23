# Branding add-on

A company's own name, colour and logo in the app, on its sign-in page and on reports. Included in **Enterprise**;
sold as an add-on on Team and Business (see the price list in `backend/plans.py`, `ADDONS`).

## Switching it on for a customer (owner)
```
python manage.py set-addon <company_id> branding on     # or off
```
Their Super Admin then fills in Workspace → Branding: name, colour, logo (PNG / JPEG / WebP up to 200 KB — SVG is
refused because it can carry scripts), sender name for report emails, and a subdomain or their own domain.

## Subdomains (owner, once)
1. Set `BRAND_ROOT_DOMAIN`, e.g. `worklog.example.com`.
2. Point a wildcard DNS record `*.worklog.example.com` at the frontend host, and add a wildcard TLS certificate.
3. Add each customer origin to `CORS_ORIGINS` (or use a reverse proxy that serves the app and `/api` on one origin).

A customer's own domain (`work.acme.com`) needs a CNAME from them to the frontend host and a certificate for it on
your side.

## Where the branding shows
- Sign-in page on the subdomain or domain (`GET /api/public/branding?host=` — reveals only name, colour and logo).
- The sidebar for everyone in the workspace.
- Weekly PDF: title, colour band and logo.
- Make.com payloads (`daily_digest`, `weekly_pdf`) carry a `branding` object (`name`, `primary_color`, `logo_url`,
  `email_from_name`) so the email scenario can use them.

Removing the add-on hides all of it at once; the settings are kept for when it's switched back on.
