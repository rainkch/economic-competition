"""Generate a local .env file with cryptographically strong random secrets (zero hardcoded credentials)."""
from __future__ import annotations

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


def main() -> None:
    if ENV_PATH.exists():
        print(f"[SKIP] {ENV_PATH} already exists. Delete it first if you want to rotate secrets.")
        return
    lines = [
        "# Auto-generated strong runtime secrets (gitignored; never commit to Git)",
        "STORAGE_MODE=docker",
        f"JWT_SECRET={secrets.token_hex(32)}",
        f"ADMIN_DEFAULT_PASSWORD={secrets.token_urlsafe(14)}",
        f"ANALYST_DEFAULT_PASSWORD={secrets.token_urlsafe(14)}",
        "MYSQL_DATABASE=fintech_regime",
        "MYSQL_USER=fintech_user",
        f"MYSQL_ROOT_PASSWORD={secrets.token_urlsafe(16)}",
        f"MYSQL_PASSWORD={secrets.token_urlsafe(16)}",
        "CLICKHOUSE_DB=fintech_ts",
        "CLICKHOUSE_USER=default",
        f"CLICKHOUSE_PASSWORD={secrets.token_urlsafe(16)}",
        f"REDIS_PASSWORD={secrets.token_urlsafe(16)}",
        "MINIO_ROOT_USER=fintech_minio",
        f"MINIO_ROOT_PASSWORD={secrets.token_urlsafe(16)}",
    ]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[OK] Generated strong random secrets in {ENV_PATH}")


if __name__ == "__main__":
    main()
