# Agent Handoff Guide — 分布式金融市场状态监控平台 (ShanghaiTech FinTech 2026)

> **For the receiving AI Agent / Developer on macOS, Linux, or Windows**:
> This source repository contains the complete application code, documentation, unit tests, Docker 16-service orchestration, and external reference snapshots (`data/reference/`).
The local working folder contains the five input datasets, a private SQLite snapshot and the restored report mirror. These runtime files remain excluded from version control. A source-only export will need a separate copy of these inputs.

## 1. Local Windows preview

Install the dependencies, then start the gateway from the project root.

```powershell
python -m pip install -r services/requirements.txt
$env:STORAGE_MODE = "local"
python -m scripts.serve_local --check
python -m scripts.serve_local
```

Open http://127.0.0.1:8765/. Run the ingestion and modeling commands in README.md if the local snapshot is absent.

## 2. Docker Compose

Double-click `start.cmd` on Windows. It generates fresh local credentials if needed. The project name is `fintech-market-source`. The dashboard uses port 3100, the API 8100, the Flink console 8181 and the MinIO console 9101. Storage and checkpoints live in the new project's volumes. See README.md for startup and validation commands.

## 3. Verification Checklist (Run After Startup)
```bash
docker compose run --rm --no-deps -v ".:/work:ro" --entrypoint python api-gateway /work/scripts/verify_submission.py --snapshot-tests
```
Live API smoke checks:
- `GET http://127.0.0.1:8765/health` -> `{"status":"ok","service":"api-gateway","storage_mode":"local"}`
- `GET http://127.0.0.1:8765/api/v1/data/sentiment/search?source_type=news&keyword=会上董秘` -> `total: 338`
- `GET http://127.0.0.1:8765/api/v1/features/diagnostics` -> three of five selected historical windows match the expected state. GMM full-sample return / volatility is `0.638` and the out-of-sample value is `0.450`.
- `GET http://127.0.0.1:8765/api/v1/system/release` should return `aligned=true`, `model_version=2026.12-holiday-v2`, 6,552 states, 1,581 signals and end date 2026-04-30.
- The December 27 release was tested locally. The Docker client in the test environment could parse Compose but could not manage the Linux engine. Validate a separate empty volume and an upgraded volume before quoting fresh production results.

## 4. Security & Confidentiality Notes
- **Never commit `data/raw/`, `data/warehouse/*.db`, or `.env` to any public Git repository** (`.gitignore` already excludes them).
- Write endpoints (e.g., creating/deleting alert rules) require JWT `admin` role. The local launcher preserves existing user hashes. Use the documented setup process on a fresh isolated deployment. Keep all credentials outside the repository.
