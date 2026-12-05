# Security

June holds your finances, notes, reminders and calendar, so everything below assumes the app may be reachable from
the internet. It is a single-user app: there is one owner and no sign-up.

## How access works

```
Browser ──(login cookie)──▶ Web app (Next.js) ──(X-June-Service-Key)──▶ Backend (FastAPI) ──▶ MongoDB
                                                                        Backend ──▶ DeepSeek / Telegram / Google
Telegram (your chat only) ◀──polling── Backend            (on this computer)
Telegram ──(secret header)──▶ /hooks/telegram, scheduler ──(Bearer)──▶ /hooks/cron   (on Vercel)
```

| Layer | Protection | Where |
|---|---|---|
| Web app login | One password, stored only as an Argon2id hash (`JUNE_OWNER_PASSWORD_HASH`). Wrong passwords are slowed down; 5 from one address, or 20 from everyone together, lock login for 15 min. Attempts are counted before the password is checked, and checked one at a time. After login only paths on this site are followed. | `june-frontend/src/actions/auth.ts`, `lib/auth/` |
| Session | Signed JWT in an `httpOnly`, `SameSite=Lax` cookie (`Secure` in production), 7 days. Changing `JUNE_SESSION_SECRET` logs everyone out. | `lib/auth/session.ts` |
| Every page, action and route | `proxy.ts` redirects without a session; then every data call checks the session again in `lib/api/api.server.ts`, which all server actions, pages and route handlers go through. | `june-frontend/src/proxy.ts` |
| Backend API | Answers only requests carrying `JUNE_SERVICE_KEY` (constant-time compare). Browsers never call it; chat and Google go through the web app. | `src/june_backend/security.py` |
| Production backend | `JUNE_ENV=production` (always on Vercel, whatever `JUNE_ENV` says): refuses to start without a key, hides `/docs` and `/openapi.json`, checks the `Host` header (set `JUNE_ALLOWED_HOSTS` to the deploy's host; on Vercel its own `*.vercel.app` addresses are added automatically), tracing off by default. WebSocket connections are refused. | `main.py`, `config.py`, `security.py` |
| Hooks (`/hooks/*`) | Outside `/api`, each with its own secret (≥ 32 chars, constant-time compare), checked before the body is read; absent (404) while the secret isn't set. The webhook is registered over HTTPS only, one update at a time, and a stranger's update can't advance the handled-update counter. | `routes/hooks.py`, `services/telegram.py` |
| Request size | 1 MB per request; chat messages 8000 characters. | `security.py`, `models/chat.py` |
| Google Calendar | The login's `state` is kept in a cookie of the browser that started it and must match on the way back, so a crafted link can't connect someone else's calendar. The refresh token is encrypted. | `app/api/integrations/google/*` |
| Model API keys | Encrypted with `JUNE_TOKEN_KEY`, never returned. Moving a model to a new address forgets its key; the `.env` DeepSeek key is only sent to `https://api.deepseek.com`. | `services/llm.py`, `agent/deepseek.py` |
| Model addresses (SSRF) | Cloud metadata, link-local and reserved addresses are refused however they are written (decimal, hex, IPv4-mapped IPv6, trailing dot) and after a DNS lookup, on saving and again before each test. On Vercel private and loopback addresses are refused too. | `net.py` |
| Account numbers | Encrypted; every response and every AI tool shows only `•••• 1234`. The full number comes only from `GET /money-sources/{id}/account-number`. | `services/finance/money_source.py` |
| Telegram | Only your private chat (`TELEGRAM_CHAT_ID`, also checked as the sender) is heard. Account numbers sent there are spoilers and are deleted after 2 minutes. | `controllers/telegram_chat.py` |
| MCP endpoints | Off unless `MCP_API_KEY` (≥ 32 chars) is set; scoped, rate-limited, deletes need confirmation. A confirmation only counts for a question the server asked (signed, single use, 5 min). | `mcp_server/core/` |
| Browser | CSP (scripts, styles and data from this site only), `X-Frame-Options: DENY`, `nosniff`, strict referrer, HSTS in production. | `june-frontend/next.config.ts` |

## What reaches DeepSeek (or any hosted model)

Before every call to a hosted model (`agent/middleware.py`, `HostedModelPrivacy`):

- **Masked** (`redaction.py`): card numbers, Sri Lankan NIC numbers, emails, phone numbers, anything after
  "password / PIN / OTP / CVV:", and long digit runs (shown as `••••1234`). Pinned notes are masked too.
- **Trimmed**: only the last ~24 messages of a conversation are sent.
- **Leaner tool results**: no timestamps, opening balances or account-holder names; account numbers only masked.
- **Never through the AI**: account numbers (the AI writes `{{account_number:<id>}}` and the app fills it in on your
  screen), and secrets in notes (the AI's note tools refuse them; use `/note` in Telegram or the Notes page).

Local models (Ollama, or any `localhost` address) get the original text. Your database keeps the original too.
LangSmith tracing is forced off unless you set it on purpose.

## Secrets

| Secret | Where | If it leaks |
|---|---|---|
| `JUNE_SERVICE_KEY` | backend `.env` + web `.env.local` (same value) | Anyone who can reach the backend can use the API. Rotate in both. |
| `JUNE_SESSION_SECRET` | web `.env.local` | Sessions can be forged. Rotate (logs you out). |
| `JUNE_OWNER_PASSWORD_HASH` | web `.env.local` | Offline guessing of your password. Pick a new password. |
| `JUNE_TOKEN_KEY` | backend `.env` | Saved API keys, the Google token and account numbers can be decrypted. **Losing it makes them unreadable.** |
| `DEEPSEEK_API_KEY` | backend `.env` | Others can spend your DeepSeek credit. Revoke at platform.deepseek.com. |
| `TELEGRAM_BOT_TOKEN` | backend `.env` | Others can read what you send the bot and send as it. Revoke with @BotFather (`/revoke`). |
| `TELEGRAM_WEBHOOK_SECRET` | backend `.env` / Vercel | Others can post fake messages as you to the webhook. Make a new one and run `scripts.telegram_webhook set` again. |
| `CRON_SECRET` | Vercel | Others can trigger reminder delivery early (nothing else). Make a new one. |
| `MONGODB_URI` | `atlas-credentials.env` (the backend reads only this full URI; URL-encode the password) | Full database access. Rotate the Atlas user's password. |

Never put real values in `.env.example`. Both apps git-ignore their env files.

## Deployment checklist

1. **Rotate** any key that was ever committed, pasted or shared (e.g. the DeepSeek key once in `.env.example`) and
   remove it from git history before pushing anywhere (`git filter-repo --replace-text`).
2. Set `JUNE_ENV=production`, a fresh `JUNE_SERVICE_KEY`, `JUNE_SESSION_SECRET` and password hash, and
   `JUNE_ALLOWED_HOSTS`. On Vercel also `TELEGRAM_WEBHOOK_SECRET` and `CRON_SECRET`.
3. Serve the web app over **HTTPS** only (e.g. Caddy or your host's TLS).
4. Keep the **backend off the internet**: no public port; only the web app's server reaches it (same machine or a
   private network). If your host can't do that, the service key still protects it, but use HTTPS between them.
5. MongoDB Atlas: allow only your server's IP, and give June a database user limited to its own database.
6. Update `GOOGLE_REDIRECT_URI` (and the Google Cloud redirect URI) to `https://<your-domain>/api/integrations/google/callback`.
7. Run `npm audit` and `uvx pip-audit` before each deploy.

## Known limits

- Login attempts are counted in memory, so they reset when the web app restarts, and several web servers would
  each count separately.
- Sessions last 7 days and can't be revoked one by one; rotate `JUNE_SESSION_SECRET` to end them all.
- The CSP allows inline scripts and styles, which Next.js needs without per-request nonces.
- Masking works on patterns. An unusual format (a number written in words, a password without "password:") can
  still reach a hosted model. Use a local model for anything you never want to leave your computer.
