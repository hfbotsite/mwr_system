# World Travel Insider — Telegram Mini App (MVP-006)

Next.js + React + TypeScript + Tailwind CSS (stack pinned by the root
`AGENTS.md`). UI components are shadcn/ui (installed with the shadcn CLI,
`components.json` / `src/components/ui/`).

## Setup

```bash
npm install
npm run build   # production build incl. type-check
npm run start   # serve the production build (default :3000)
npm run lint
```

## Environment variables (build time, all optional)

| Variable | Default | Purpose |
|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8001` | Backend API base URL |
| `NEXT_PUBLIC_DEV_INITDATA` | unset | **Dev/test only**: a ready Telegram `initData` string used when the app runs outside Telegram. MUST NOT be set in production builds — a production build fails on purpose when it is set (guard in `next.config.ts`, see `MINI_APP_UX.md` §3). To generate one for the dev bot, sign the test payload with the bot token (see `backend/tests/test_miniapp.py::build_init_data`). |

## Auth flow

1. The official Telegram WebApp SDK is loaded in the root layout.
2. At startup the app takes `Telegram.WebApp.initData` and exchanges it for
   a bearer session via `POST {API_BASE}/api/v1/miniapp/auth`. The signature
   and `auth_date` freshness are verified SERVER-side; the client never
   fakes identity.
3. The token is kept in memory only — never persisted to `localStorage`
   (XSS impact minimization, review MVP-006a); every app boot re-exchanges
   the initData, and every `/me/*` request carries
   `Authorization: Bearer`.
4. Without Telegram (and without `NEXT_PUBLIC_DEV_INITDATA`) the app shows
   the "Open via Telegram" screen.

## Sections (ТЗ §4.10)

`/` Home · `/travel` · `/travel-advantage` · `/membership` · `/income` ·
`/business` · `/faq` · `/consultation` · `/interests` · `/settings`
(Language & Country incl. privacy consents). Bottom navigation + section
grid on Home. Localization: RU + EN (flat dictionaries in
`src/lib/i18n/`, language from the user profile).

## Compliance notes

* Branding is text-only "World Travel Insider"; no third-party logos, no
  "INDEPENDENT DISTRIBUTOR" wording (appears only together with the
  corresponding logo on real, approved materials), no income promises.
* Content sections Travel Advantage / Membership / Income Opportunity /
  Business are neutral "materials in preparation" placeholders until the
  compliance content gates pass.
* Consents: append-only via `POST /me/consents`; withdrawal is always
  available in Settings (acceptance scenario ТЗ §7.2-16).
