"""Use an optional offline copy, with the same digest check as online builds."""
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

for name, digest, url in (
    ("minio.deb", "b30e6385c23edbfb1a3e75d6c84d6b082affadd59a8bcced564e773737587559",
     "https://github.com/minio/minio/releases/download/RELEASE.2024-10-02T17-50-41Z/minio_20241002175041.0.0_amd64.deb"),
    ("ecj.jar", "3941fa3b68807ccd54b9690de14ba07604b7a23bb13e32ef79ae7b46bf6253a2",
     "https://repo.maven.apache.org/maven2/org/eclipse/jdt/ecj/3.27.0/ecj-3.27.0.jar"),
    ("kafka.jar", "c3eda3cd295c1cdfb1dcbae4e0fd318d82e2dd6f073328e30cd79f1d9a990775",
     "https://repo.maven.apache.org/maven2/org/apache/flink/flink-sql-connector-kafka/3.2.0-1.19/flink-sql-connector-kafka-3.2.0-1.19.jar"),
):
    if name not in sys.argv[1:]:
        continue
    path = Path(name)
    if not path.exists():
        if name.endswith(".jar"):
            urls = [url.replace("https://repo.maven.apache.org/maven2", base)
                    for base in ("https://maven.aliyun.com/repository/central",
                                 "https://repo.huaweicloud.com/repository/maven")]
        else:
            urls = ["https://dl.min.io/server/minio/release/linux-amd64/archive/" + url.split("/")[-1],
                    "https://ghfast.top/" + url]
        for source_url in [url, *urls]:
            try:
                with urllib.request.urlopen(source_url, timeout=45) as source, path.open("wb") as target:
                    shutil.copyfileobj(source, target)
                if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                    break
                print(f"Rejected {name}: SHA256 mismatch at {source_url}", flush=True)
            except (OSError, ValueError) as exc:
                print(f"Download failed at {source_url}: {exc}", flush=True)
            path.unlink(missing_ok=True)
        else:
            raise SystemExit(f"No verified download available for {name}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"Invalid SHA256 for {name}")
