# 15 — Security Operations (VELTRIX)

## 1. Endpoint Classification & Access Control
| Endpoint | Visibility | Protection |
|---|---|---|
| `GET /health` | Public | Rate-limit exempt for uptime monitors; returns only boolean/status fields (never DB URLs or secrets). |
| `GET /api/assets`, `/api/prices/*`, `/api/analysis/*`, `/api/currency/rates`, `/api/predictions/*`, `/api/ml/*`, `/api/data/quality`, `/api/collector/status` | Public Read-Only | Per-IP sliding-window rate limiter (`API_RATE_LIMIT_PER_MINUTE=120`), strict CORS allowlist (`allow_methods=["GET"]`), `Cache-Control: no-store`, validated query params. |
| `POST /api/telegram/webhook` | Server-to-Server | Verified via `hmac.compare_digest` on `X-Telegram-Bot-Api-Secret-Token` (`403` on mismatch), strict `TELEGRAM_ALLOWED_CHAT_IDS` deny-by-default inside handler, single-active-request per chat. |
| `/docs`, `/redoc`, `/openapi.json` | Disabled in Production | Automatically disabled when `ENV=production`. |

## 2. Security Controls Verified
- **Secrets Hygiene**: `.env` and `.env.local` are ignored by `.gitignore` and `frontend/.gitignore`. Only `NEXT_PUBLIC_API_BASE_URL` exists in `frontend/`; zero DB/API/bot secrets are bundled into browser code.
- **Production VPS Permissions**: `/etc/veltrix/backend.env` must be `chmod 600` and owned by non-root user `veltrix:veltrix`. All `systemd` units run with `NoNewPrivileges=true`, `PrivateTmp=true`, `ProtectSystem=strict`.
- **HTTP Security Headers**:
  - FastAPI middleware: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Cache-Control: no-store` (`/api/*`).
  - Next.js (`frontend/next.config.ts`): `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`.
  - Caddy (`deploy/caddy/Caddyfile`): `Strict-Transport-Security`, `-Server`, automatic TLS 1.3.
- **Safe Error Handling**: Global FastAPI exception handler returns `{"detail": "Internal server error."}` without stack traces; `TelegramBotClient` never includes `TELEGRAM_BOT_TOKEN` in exceptions or logs.
- **Database Isolation**: All tables reside in `gram_market` with RLS deny-by-default; connections require TLS (`sslmode=require`). Schema `public` is never modified.

## 3. Secret Rotation Procedure
1. **Telegram Bot Token**: Revoke/regenerate via `@BotFather` (`/revoke`), update `TELEGRAM_BOT_TOKEN` in `/etc/veltrix/backend.env`, restart `veltrix-backend.service` (or `veltrix-telegram.service`), and re-register webhook if using webhook mode.
2. **Webhook Secret**: Generate a new 32+ char random string, update `TELEGRAM_WEBHOOK_SECRET`, restart `veltrix-backend.service`, and re-call `setWebhook` with the new `secret_token`.
3. **Database Password**: Rotate in Supabase Dashboard → Settings → Database, update `DATABASE_URL` in `/etc/veltrix/backend.env`, restart both `veltrix-backend.service` and `veltrix-collector.service`.
