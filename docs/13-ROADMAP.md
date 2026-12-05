# 13 — Roadmap Pengembangan (VELTRIX)

| Phase | Nama | Status | Ringkasan |
|-------|------|--------|-----------|
| Phase 0 | Repository Audit | Selesai | Audit repo, runtime lokal, dan arsitektur minimal. |
| Phase 1 | Database Foundation | Selesai | Schema `gram_market` sudah aktif di Supabase; identitas native GRAM (`the-open-network`, `contract_address=NULL`) terkonfirmasi. |
| Phase 2 | Backend & Data Collector | Selesai (terverifikasi live — Phase 2.1 lulus) | FastAPI, adapter CoinGecko, seed native GRAM, collector mandiri, monitoring `collector_runs`, unit tests, dan verifikasi end-to-end ke Supabase. |
| Phase 3 | Dashboard | Selesai (terverifikasi live) | Next.js App Router + TypeScript + Tailwind + shadcn/ui + Recharts (dark mode), data pasar live GRAM, status collector, dan uji browser desktop/mobile lulus. |
| Phase 4 | Market Analysis | Selesai (terverifikasi live) | Pure-Python indicators (SMA/EMA/RSI/MACD), Trend/Volatility/Momentum, 4 endpoint `/api/analysis/*`, panel Market Intelligence live, 18 unit tests & browser check lulus. |
| Phase 5 | Dynamic Currency, Reliability, Go Collector & ML Readiness | Selesai (Infrastruktur & Automasi); Live ML Training `NEEDS MORE DATA` | Dynamic USD/IDR (`Frankfurter ECB`), Hybrid Go Collector (`collector-go/`), Task Scheduler (`scripts/collector-task.ps1`), 60s auto-refresh, `market_condition`, dan ML qualification gating (`9` valid snapshots saat ini; live training menunggu akumulasi histori). |
| Phase 6 | Telegram Bot & Alert Engine | Selesai (Kode & Unit Test); Live Telegram `BLOCKED` | `backend/app/telegram_bot.py`, `POST /api/telegram/webhook`, 8 perintah informasional, strict allowlist, `AlertEvaluator`, dan 7 unit test mock lulus; uji live menunggu `TELEGRAM_BOT_TOKEN` & `TELEGRAM_ALLOWED_CHAT_IDS`. |
| Phase 7 | Testing, Security & Final Audit | Selesai (Pre-Live-ML & Pre-Live-Telegram) | `49/49` Python tests, `6/6` Go tests, `tsc`/`lint`/`build`, multi-viewport browser (`0` overflow, `0` console error), audit keamanan & latensi 8 endpoint live selesai. |
