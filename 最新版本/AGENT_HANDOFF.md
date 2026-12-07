# Agent Handoff Guide — 分布式金融市场状态监控平台 (ShanghaiTech FinTech 2026)

> **For the receiving AI Agent / Developer on macOS, Linux, or Windows**:
> This source repository contains the complete application code, documentation, unit tests, Docker 15-service orchestration, and external reference snapshots (`data/reference/`).
> **Confidentiality note**: The pure source package intentionally excludes competition raw datasets (`data/raw/`), the pre-built SQLite warehouse (`data/warehouse/fintech_platform.db`), and the 1,000 research report Markdowns (`data/minio/`). If you are starting from a clean source checkout, place the official competition dataset into `data/raw/` and run the 3-step build below (`ingest_all` → `feature_regime` → `quadrant_state`); if you received a separate offline `fintech_platform.db` + `data/minio/` package, place them in `data/` (or set `LOCAL_DB_PATH`) and start directly.

---

## 1. Fastest Way to Reproduce Locally (macOS / Linux / Windows)

If `data/warehouse/fintech_platform.db` and `data/minio/research-reports/` are already provided offline, you can skip steps 1–3 of data ingestion and start `uvicorn` directly; otherwise run the 3-step pipeline after placing raw files in `data/raw/`.

### macOS / Linux
```bash
cd shanghaitech-fintech-platform
python3 -m venv .venv
source .venv/bin/activate

# On macOS (especially Apple Silicon), LightGBM requires OpenMP:
# brew install libomp

pip install -r services/requirements.txt

# Start API Gateway + Self-Developed 6-Tab Web Dashboard:
uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8000
```
Open: `http://127.0.0.1:8000/`

### Windows (PowerShell)
```powershell
cd shanghaitech-fintech-platform
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r services/requirements.txt
uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8000
```
Open: `http://127.0.0.1:8000/`

---

## 2. Full Rebuild from Scratch (Optional, if `data/raw/` is present)
```bash
python -m pipeline.ingest_all      # Ingests all 5 datasets + builds 900k FTS5 trigram index (~2-3 min)
python -m pipeline.feature_regime  # Builds 22 features, GMM+EMA & Jump models, backtests (~4 sec)
```

---

## 3. Full 14-Container Docker Compose Mode (macOS / Linux / Windows with Docker Desktop)
Zero hardcoded secrets exist in the repo — generate strong random secrets into `.env` first:
```bash
python3 scripts/gen_env.py
docker compose up -d --build
```
Services exposed after startup:
- Web Frontend (Nginx): `http://localhost:3000`
- API Gateway + Swagger + GraphQL: `http://localhost:8000` / `/docs` / `/graphql`
- Apache Flink 1.19 Web UI (auto-submitted `FlinkRealtimeMarketFeatureAndCEPJob`): `http://localhost:8081`
- MinIO Console: `http://localhost:9001`

---

## 4. Verification Checklist (Run After Startup)
```bash
pytest -q                          # Expected: 14 passed (~50% coverage > 30%)
python3 scripts/verify_submission.py  # Expected: 7/7 PASS
```
Live API smoke checks:
- `GET http://127.0.0.1:8000/health` -> `{"status":"ok","service":"api-gateway","storage_mode":"local"}`
- `GET http://127.0.0.1:8000/api/v1/data/sentiment/search?source_type=news&keyword=会上董秘` -> `total: 338` (<50ms via FTS5)
- `GET http://127.0.0.1:8000/api/v1/features/diagnostics` -> 5/5 historical events passed, Full Net Sharpe `0.782`, OOS Net Sharpe `0.348`

## 5. Security & Confidentiality Notes
- **Never commit `data/raw/`, `data/warehouse/*.db`, or `.env` to any public Git repository** (`.gitignore` already excludes them).
- Write endpoints (e.g., creating/deleting alert rules) require JWT `admin` role. To set a known local admin password on a fresh DB, export `ADMIN_DEFAULT_PASSWORD=<your-strong-password>` and `JWT_SECRET=<32-char-secret>` before starting.
