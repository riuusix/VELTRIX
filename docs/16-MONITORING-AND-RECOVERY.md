# 16 — Monitoring, Backup & Disaster Recovery (VELTRIX)

## 1. Observability Matrix (No False Positives)
A healthy backend does **not** imply fresh market data. Monitor each signal independently:

| Layer | Signal / Endpoint | Healthy Condition | Unhealthy Action |
|---|---|---|---|
| **Backend & DB** | `GET /health` | `status == "ok"`, `backend == "online"`, `database == "connected"` | Check `journalctl -u veltrix-backend -n 50` and Supabase status. |
| **Collector Process** | `systemctl is-active veltrix-collector` | `active` | `sudo systemctl restart veltrix-collector` |
| **Data Freshness** | `GET /api/collector/status` & `/api/data/quality` | Latest run `status == "success"`, age `<= 180s` | Check CoinGecko 429/network logs in `journalctl -u veltrix-collector`. |
| **Telegram Bot** | `GET /health` (`telegram_configured: true`) + `/status` command | Bot responds within `< 5s` | Verify webhook (`getWebhookInfo`) or `systemctl status veltrix-telegram`. |
| **ML Readiness** | `GET /api/ml/readiness` | Honest per-horizon gating (`evaluation_ready`) | Continue collecting data; do not force training before qualification. |

## 2. Log Management & Rotation
- All VPS services log to `systemd-journald` (never printing `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, or `TELEGRAM_WEBHOOK_SECRET`).
- Bound journal disk usage in `/etc/systemd/journald.conf`:
  ```ini
  [Journal]
  SystemMaxUse=200M
  MaxRetentionSec=14day
  ```
  Apply via `sudo systemctl restart systemd-journald`.

## 3. Backup & Disaster Recovery
- **Supabase Project**: `TrackerThings` (`uflnrwethcwkxjvsngqv`, Postgres `17.11`, `ap-southeast-2`, `ACTIVE_HEALTHY`).
- **Backup Reality Check**: Automated daily backups and Point-in-Time Recovery (PITR) depend on the Supabase billing tier (Free tier does **not** include automated downloadable backups). **Do not assume automated backups exist** without verifying in Supabase Dashboard → Database → Backups.
- **Recommended Logical Backup (Zero Cost, Cron on VPS)**:
  Schedule a weekly schema-only/data dump of `gram_market` using `pg_dump --schema=gram_market --format=custom` to an encrypted off-host location, retaining the last 4 backups.
- **Recovery Procedures**:
  1. **Database Restore**: Restore `gram_market` dump via `pg_restore --schema=gram_market --clean --if-exists` (never touch `public`), then verify `SELECT count(*) FROM gram_market.market_prices;`.
  2. **Environment Recovery**: Recreate `/etc/veltrix/backend.env` from your password manager using `docs/18-ENVIRONMENT-REFERENCE.md` (`chmod 600`).
  3. **Service Recovery**: Re-run `deploy/scripts/deploy-vps.sh` to rebuild the Go collector, refresh Python `.venv`, and restart `systemd` services.
  4. **Frontend Recovery**: Trigger a redeploy or instant rollback in Vercel Dashboard.
