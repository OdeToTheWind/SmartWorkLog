# WhatsApp

People can send their daily update, log time and answer approvals from WhatsApp, with the same commands as Telegram.
It uses Meta's **WhatsApp Cloud API**. Until the settings below are filled in, WhatsApp stays off and the app says so.

## What you need (owner, one time)
1. A Meta Business account and a **WhatsApp Business** phone number that isn't used in the normal WhatsApp app
   (Meta Business Suite → WhatsApp Manager → add a phone number).
2. A Meta app with the **WhatsApp** product (developers.facebook.com → My Apps → Create app → Business).
3. A **permanent access token** for a System User with `whatsapp_business_messaging` permission
   (Business Settings → Users → System users → Generate token).

## Settings (backend `.env`)
| Variable | Where to find it |
|---|---|
| `WHATSAPP_TOKEN` | the permanent token from step 3 |
| `WHATSAPP_PHONE_NUMBER_ID` | WhatsApp → API Setup → *Phone number ID* (not the phone number) |
| `WHATSAPP_APP_SECRET` | App settings → Basic → *App secret* (used to check every message really came from Meta) |
| `WHATSAPP_VERIFY_TOKEN` | any long random text you make up; paste the same text in the webhook form below |
| `WHATSAPP_DISPLAY_NUMBER` | the number as people should see it, e.g. `+91 98xxx xxxxx` (shown on the linking screen) |

Then in the Meta app: WhatsApp → Configuration → Webhook:
- Callback URL: `{PUBLIC_BASE_URL}/api/whatsapp/webhook`
- Verify token: your `WHATSAPP_VERIFY_TOKEN`
- Subscribe to the **messages** field.

## How people link their number
History → WhatsApp → **Link WhatsApp** shows a code. They send `LINK 12345678` to the company number from their own
phone within 10 minutes. Five wrong codes from a number in an hour blocks that number for the hour.

## Commands
Free text is taken as the daily update. Also: `/tasks`, `/log 2h website`, `/in office`, `/out`,
and for approvers `/requests`, `/ok L1a2b3`, `/no T4c5d6 needs more detail`.

## Costs and rules
Meta charges per conversation (business-initiated messages cost more than replies). This app only replies to
messages people send, so most traffic is in the cheaper *service* category. Meta's rules don't allow promotional
messages without templates — the app sends none.
