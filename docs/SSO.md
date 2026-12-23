# Single sign-on (Google Workspace, Microsoft Entra ID)

With SSO a company's people sign in with their work Google or Microsoft account. Only people already added to the
workspace can sign in — SSO never creates accounts. A company can **require** SSO; Super Admins can still use a password,
so a provider outage never locks the owner out.

## Owner step: create the two sign-in apps (once per server)
Callback URLs are `{PUBLIC_BASE_URL}/api/sso/callback/google` and `{PUBLIC_BASE_URL}/api/sso/callback/microsoft`.
`FRONTEND_URL` must be the app's address (people land on `{FRONTEND_URL}/sso` after signing in).

**Google** — console.cloud.google.com → APIs & Services:
1. OAuth consent screen → *External*, app name, support email; scopes `openid`, `email`, `profile`; publish it.
2. Credentials → Create credentials → OAuth client ID → *Web application*; add the Google callback URL.
3. Put the client id and secret in `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET`.

**Microsoft** — entra.microsoft.com → App registrations → New registration:
1. Supported accounts: *Accounts in any organizational directory (multitenant)*.
2. Redirect URI (Web): the Microsoft callback URL.
3. Certificates & secrets → New client secret. Put the Application (client) id and the secret value in
   `MS_OAUTH_CLIENT_ID` / `MS_OAUTH_CLIENT_SECRET`.

Restart the backend. Workspace → Single sign-on now offers the provider(s) you set up.

## Customer step (their Super Admin, in the app)
Workspace → Single sign-on: pick the provider, enter the email domain(s) (e.g. `acme.com`), and for Microsoft the
Directory (tenant) id from their Entra overview page. Tick **Require SSO** when everyone has tried it.

## What is checked
State and PKCE on every sign-in (each state works once, for 10 minutes), the ID token's issuer, audience, expiry and
nonce; for Google the Workspace domain (`hd`) must be one of the company's domains and the email verified; for Microsoft
the tenant must be the company's. The email must belong to an active person in that company.
