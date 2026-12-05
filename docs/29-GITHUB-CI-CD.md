# 29 — GitHub CI/CD & Automatic Deployment (VELTRIX Phase B1)

## 1. GitHub Actions Workflow (`.github/workflows/ci.yml`)
Triggered automatically on every `push` to `main` and every `pull_request` targeting `main`.

| Job | Runner | Cached Dependencies | Verification Commands |
|---|---|---|---|
| **Backend** | `ubuntu-latest` (Python `3.13`) | `backend/requirements.txt` (`pip`) | `PYTHONPATH=. pytest -v` |
| **Collector** | `ubuntu-latest` (Go from `collector-go/go.mod`) | `collector-go/go.sum` | `go vet ./...`, `go test -v ./...`, `go build -trimpath -ldflags="-s -w" -o collector .` |
| **Frontend** | `ubuntu-latest` (Node `20`) | `frontend/package-lock.json` (`npm`) | `npm ci`, `npx tsc --noEmit`, `npm run lint`, `npm run build` |

### CI Security Properties
- Requires **zero GitHub Actions secrets** (all tests run deterministically offline via mocks).
- Never prints environment secrets or accesses production Supabase credentials.
- Fails loudly on any Python, Go, TypeScript, ESLint, or Next.js build error.

## 2. Automatic Deployment Flow (GitHub → Vercel)
1. Developer pushes to feature branch / opens PR → **GitHub Actions CI** runs all 3 jobs + **Vercel** builds an isolated Preview deployment.
2. PR merges / pushes to `main` → **GitHub Actions CI** verifies `main` + **Vercel** automatically promotes the `frontend/` build to Production.
3. Recommended GitHub Branch Protection on `main`: require status checks `Backend (Python pytest)`, `Collector (Go vet, test & build)`, and `Frontend (Next.js typecheck, lint & build)` before merge.

## 3. Known Limitations & Remaining External Blockers
- CI workflow will execute on GitHub once committed and pushed to `riuusix/VENTRIX` (`main`).
- Vercel automatic deployments require the user to connect `riuusix/VENTRIX` inside Vercel Dashboard and configure `NEXT_PUBLIC_API_BASE_URL`.
- Continuous 60s data collection is **not** handled by GitHub Actions or Vercel; it remains on the local Go Collector until Phase B2 (Cloudflare Worker) or VPS deployment.
