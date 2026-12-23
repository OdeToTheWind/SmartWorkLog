# Google Play release

The Android app is a Trusted Web Activity: a thin shell around the web app, built with Bubblewrap from
`android/twa-manifest.json`. It works offline the same way the web app does (roadmap 2.3). Building and signing is in
[`PLAYSTORE_UPLOAD.md`](../PLAYSTORE_UPLOAD.md); this page is the Play Console side.

## Owner steps
1. **Developer account** — play.google.com/console, one-time US$25, organisation account (needs a D-U-N-S number).
2. **Point the app at your address** — `cd android && ./configure.sh https://app.your-domain.com com.yourco.worklog`
   (the package id can never change after the first upload). Then `./build.sh`.
3. **Link app and site** — `./assetlinks.sh <bubblewrap fingerprint>`; after the first upload add Play's own key:
   `./assetlinks.sh <bubblewrap fingerprint> <Play Console → Setup → App signing SHA-256>`. Redeploy the frontend and
   check `https://app.your-domain.com/.well-known/assetlinks.json` loads. Without it the app shows an address bar.
4. **Create the app** in Play Console and upload `app-release-bundle.aab` to *Internal testing* first.

## Store listing (draft)
- **Name:** Smart WorkLog — daily updates & time
- **Short description (80):** Daily updates, time, leave and approvals for your team — with an AI assistant.
- **Full description:**
  Smart WorkLog is the work app your company uses for daily updates, time logs, attendance, leave and approvals.
  • Send your daily update in a minute — or from Telegram or WhatsApp
  • Track time with one tap; it can start when you begin a task
  • Check in and out, see your shifts, request leave and see your balances
  • Managers approve leave, timesheets, claims and shift swaps on the go
  • Works without a connection and syncs when you're back online
  Your account comes from your employer's workspace. Sign in with the email they gave you.
- **Category:** Business. **Contact email:** a support address you read. **Privacy policy:** `https://<site>/legal/privacy`.
- **Screenshots:** 2–8 phone screenshots (1080×1920): Daily update, Work log, Roster, Leave, Jarvis.

## App content answers
| Question | Answer |
|---|---|
| Account deletion URL | `https://<your app address>/account-deletion` (in-app: History → Delete my account) |
| Target audience | 18 and over; not designed for children |
| Ads | No |
| Government / financial / health app | No |
| Content rating | Questionnaire → "Productivity / business", no violence, no user-to-user public content → Everyone |

## Data safety form
Data is collected to run the service for the employer; nothing is sold or used for ads. Encrypted in transit (HTTPS).
Users can request deletion (above).

| Data type | Collected | Why | Optional? |
|---|---|---|---|
| Name, email | Yes | Account management | Required |
| Approximate location | Only if the person allows it at check-in, and only when their employer's policy asks | App functionality (attendance) | Optional (or as the employer's policy requires) |
| Photos / files | Only files the person uploads (receipts, attachments) | App functionality | Optional |
| App activity (in-app actions, work entries) | Yes | App functionality, analytics shown to the person and their managers | Required |
| Messages | Daily updates and chat-bot messages the person sends | App functionality | Required for those features |
| Crash logs / diagnostics | Yes if `SENTRY_DSN` is set | App performance | Required |

Shared with third parties: only processors acting for us (hosting, the AI provider if the employer turns AI on,
Telegram/WhatsApp if the person links them). Declare these as *service providers*, which Play doesn't count as
sharing.

## Release checklist
- [ ] `assetlinks.json` live and listing both fingerprints
- [ ] Internal testing on 2+ real phones: sign-in, offline update then sync, check-in with and without location
- [ ] Privacy policy and deletion URL open without signing in
- [ ] Bump `appVersionCode` in `twa-manifest.json` for every upload (`./build.sh` does this on update)
