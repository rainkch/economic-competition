"""Create runtime credentials once per Compose project, including when .env is absent."""
from __future__ import annotations

import json
import os
import secrets
import shlex
from pathlib import Path

ROOT = Path("/run/keys")
DB_KEYS = {"MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD", "CLICKHOUSE_PASSWORD", "REDIS_PASSWORD", "MINIO_ROOT_PASSWORD"}
GROUPS = {
    "mysql": ["MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD"],
    "clickhouse": ["CLICKHOUSE_PASSWORD"],
    "redis": ["REDIS_PASSWORD"],
    "minio": ["MINIO_ROOT_PASSWORD"],
    "app": [
        "MYSQL_PASSWORD",
        "CLICKHOUSE_PASSWORD",
        "REDIS_PASSWORD",
        "MINIO_ROOT_PASSWORD",
        "ADMIN_DEFAULT_PASSWORD",
        "ANALYST_DEFAULT_PASSWORD",
        "JWT_SECRET",
    ],
}


def main() -> None:
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    path = ROOT / "values.json"
    all_keys = sorted(set().union(*GROUPS.values()))

    if path.exists():
        values = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for key in all_keys:
            env_val = os.getenv(key, "").strip()
            if key not in values or not values[key]:
                values[key] = env_val or (secrets.token_hex(32) if key == "JWT_SECRET" else secrets.token_urlsafe(24))
                changed = True
            elif env_val and env_val != values[key]:
                if key in DB_KEYS:
                    # Stateful DB volumes keep the password initialized at volume creation time
                    print(f"[WARN] Keeping existing volume credential for {key} (run `docker compose down -v` to rotate DB passwords).")
                else:
                    values[key] = env_val
                    changed = True
        if changed:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(values, indent=2), encoding="utf-8")
            tmp.replace(path)
    else:
        values = {
            key: os.getenv(key, "").strip()
            or (secrets.token_hex(32) if key == "JWT_SECRET" else secrets.token_urlsafe(24))
            for key in all_keys
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(values, indent=2), encoding="utf-8")
        tmp.replace(path)

    for name, keys in GROUPS.items():
        tmp = ROOT / f"{name}.tmp"
        tmp.write_text("".join(f"export {k}={shlex.quote(values[k])}\n" for k in keys), encoding="utf-8")
        tmp.replace(ROOT / name)
    print("[READY] Runtime credentials prepared.")


if __name__ == "__main__":
    main()
