"""Create runtime credentials once per Compose project, including when .env is absent."""
import json
import os
import secrets
import shlex
from pathlib import Path

ROOT = Path("/run/keys")
groups = {
    "mysql": ["MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD"],
    "clickhouse": ["CLICKHOUSE_PASSWORD"],
    "redis": ["REDIS_PASSWORD"],
    "minio": ["MINIO_ROOT_PASSWORD"],
    "app": ["MYSQL_PASSWORD", "CLICKHOUSE_PASSWORD", "REDIS_PASSWORD", "MINIO_ROOT_PASSWORD",
            "ADMIN_DEFAULT_PASSWORD", "ANALYST_DEFAULT_PASSWORD", "JWT_SECRET"],
}


def main():
    os.umask(0o077)
    path = ROOT / "values.json"
    if path.exists():
        values = json.loads(path.read_text())
        for key, value in values.items():
            if os.getenv(key) and os.environ[key] != value:
                raise SystemExit(f"{key} differs from the existing deployment. Restore the original .env.")
    else:
        values = {key: os.getenv(key) or secrets.token_urlsafe(32)
                  for key in set().union(*groups.values())}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(values))
        tmp.replace(path)
    for name, keys in groups.items():
        tmp = ROOT / (name + ".tmp")
        tmp.write_text("".join(f"export {k}={shlex.quote(values[k])}\n" for k in keys))
        tmp.replace(ROOT / name)
    print("Runtime credentials ready.")


if __name__ == "__main__":
    main()
