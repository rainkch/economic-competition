# Agent Handoff Guide — 分布式金融市场状态监控平台 (ShanghaiTech FinTech 2026)

> **For the receiving AI Agent / Developer on macOS, Linux, or Windows**:
> This source repository contains the complete application code, documentation, unit tests, Docker 16-service orchestration, and external reference snapshots (`data/reference/`).
The local working folder contains the five input datasets, a private SQLite snapshot and the restored report mirror. These runtime files remain excluded from version control. A source-only export will need a separate copy of these inputs.

## 1. Local Windows preview

Install the dependencies, then start the gateway from the project root.

```powershell
python -m pip install -r services/requirements.txt
$env:STORAGE_MODE = "local"
python -m uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8765
```

Open http://127.0.0.1:8765/. Run the ingestion and modeling commands in README.md if the local snapshot is absent.

## 2. Docker Compose

Double-click `start.cmd` on Windows. It generates fresh local credentials if needed. The project name is `fintech-market-source`. The dashboard uses port 3100, the API 8100, the Flink console 8181 and the MinIO console 9101. Storage and checkpoints live in the new project's volumes. See README.md for startup and validation commands.

## 4. Verification Checklist (Run After Startup)
```bash
pytest -q                          # Expected: 40 passed (needs the local warehouse; ~49% coverage)
python3 scripts/verify_submission.py  # Expected: 7/7 PASS
```
Live API smoke checks:
- `GET http://127.0.0.1:8765/health` -> `{"status":"ok","service":"api-gateway","storage_mode":"local"}`
- `GET http://127.0.0.1:8765/api/v1/data/sentiment/search?source_type=news&keyword=会上董秘` -> `total: 338` (<50ms via FTS5)
- `GET http://127.0.0.1:8765/api/v1/features/diagnostics` -> 5/5 historical events passed, Full Net Sharpe `0.782`, OOS Net Sharpe `0.348`

## 5. Security & Confidentiality Notes
- **Never commit `data/raw/`, `data/warehouse/*.db`, or `.env` to any public Git repository** (`.gitignore` already excludes them).
- Write endpoints (e.g., creating/deleting alert rules) require JWT `admin` role. To set a known local admin password on a fresh DB, export `ADMIN_DEFAULT_PASSWORD=<your-strong-password>` and `JWT_SECRET=<32-char-secret>` before starting.
