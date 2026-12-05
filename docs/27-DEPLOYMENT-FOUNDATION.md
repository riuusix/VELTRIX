# 27 — Deployment Foundation Audit & Architecture (VELTRIX Phase B1)

**Repository**: `riuusix/VENTRIX` (branch `main`)  
**Scope**: Vercel Frontend deployment readiness, FastAPI Vercel Python Runtime compatibility audit, and GitHub CI foundation. *(Cloudflare Worker ingestion is deferred to Phase B2.)*

## 1. Frontend Deployment Readiness (`frontend/` on Vercel) — **PASS (Local)**
- **Framework**: Next.js `16.4.6` App Router, TypeScript `5`, Tailwind CSS `4.3`, Recharts `3.11`, shadcn/ui.
- **API URL**: Configurable via `NEXT_PUBLIC_API_BASE_URL` in `frontend/lib/api.ts` (only fallback to `http://localhost:8000` is for local dev; zero other `localhost` references exist).
- **Supabase Isolation**: Zero Supabase client/keys in `frontend/`; browser communicates exclusively with FastAPI.
- **Security Headers**: Configured in `frontend/next.config.ts` (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`).
- **Vercel Config**: `frontend/vercel.json` (`framework: "nextjs"`). Set Vercel **Root Directory** = `frontend`.

## 2. FastAPI Backend Compatibility Audit (`backend/` on Vercel Python Runtime) — **PARTIAL (With Documented Constraints)**
| Category | Routes / Components | Vercel Serverless Compatibility | Notes |
|---|---|---|---|
| **Stateless Read-Only API** | `/health`, `/api/assets`, `/api/prices/*`, `/api/collector/status`, `/api/analysis/*`, `/api/currency/rates`, `/api/predictions/*`, `/api/ml/*`, `/api/data/quality` | **Compatible** (ASGI via `backend/api/index.py` + `backend/vercel.json`) | Uses Supabase Transaction Pooler (port `6543`, `prepare_threshold=None`). |
| **Telegram Webhook** | `POST /api/telegram/webhook` | **Compatible with caveat** | `X-Telegram-Bot-Api-Secret-Token` works statelessly; in-memory `ActiveRequestRegistry` only locks within a single warm lambda instance, not across concurrent cold instances. |
| **ML Artifacts & Bundle Size** | `scikit-learn==1.6.1`, `backend/artifacts/ml/` | **Constrained** | Vercel's 250 MB unzipped Python limit may be exceeded by `scikit-learn` + `numpy` + `scipy`; filesystem is ephemeral/read-only (cannot persist trained `.joblib` at runtime). Because `app/ml.py` lazy-imports `scikit-learn`, inference is only needed once models qualify. |
| **Long-Running Jobs** | Go Collector (`collector-go/`), Telegram Polling (`python -m app.telegram_bot`), ML Training (`python -m app.train_models`) | **Incompatible (Must stay outside Vercel)** | Must run on a persistent host (local Windows Task Scheduler temporarily, Cloudflare Worker in Phase B2, or Linux VPS). |

### Minimal Entrypoint Added
- `backend/api/index.py` exports `app` from `app.main` for Vercel Python Runtime without modifying `app/main.py` or local Uvicorn workflows.
- **Fallback Recommendation**: If Vercel Python build hits the 250 MB bundle limit due to `scikit-learn`, deploy `backend/` on the Ubuntu VPS (`deploy/systemd/veltrix-backend.service`) or omit `scikit-learn` from serverless API runtime until qualified models are stored externally.

## 3. Vercel Setup Instructions (External User Action Required)
1. **Frontend Project (Required)**:
   - In Vercel Dashboard → **Add New Project** → import `riuusix/VENTRIX`.
   - Set **Root Directory** to `frontend`.
   - Set **Production Branch** to `main` (PRs & other branches automatically get Preview deployments).
   - Add Environment Variable: `NEXT_PUBLIC_API_BASE_URL` = your deployed FastAPI HTTPS URL.
2. **Backend Project (Optional on Vercel, or use VPS)**:
   - Import `riuusix/VENTRIX` as a second Vercel project with **Root Directory** = `backend`, or deploy on VPS per `docs/17-PRODUCTION-DEPLOYMENT.md`.
   - Set all required server-side secrets (see `docs/28-DEPLOYMENT-ENVIRONMENT.md`) and set `CORS_ORIGINS` to the exact Vercel frontend URL.
