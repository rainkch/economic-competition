"""Create a runtime-only package. Build on a connected machine, deploy without a registry."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def docker(*args, capture=False):
    return subprocess.run(["docker", *args], cwd=ROOT, check=True,
                          stdout=subprocess.PIPE if capture else None, text=True).stdout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path, help="New directory outside the source tree")
    parser.add_argument("--local", action="store_true", help="Windows: check existing images instead of rebuilding")
    parser.add_argument("--include-raw", action="store_true", help="Private transfer only")
    parser.add_argument("--zip", action="store_true", help="Also make a single transferable ZIP")
    args = parser.parse_args()
    out = args.destination.resolve()
    if ROOT == out or ROOT in out.parents or out.exists() or (args.zip and Path(str(out)+".zip").exists()):
        parser.error("Choose an unused destination outside the source tree")
    if args.include_raw and not (ROOT / "data/raw/目标资产价格变量").is_dir():
        parser.error("Missing competition data/raw")
    images = sorted(set(docker("compose", "config", "--images", capture=True).splitlines()))
    if not images:
        raise SystemExit("Empty Compose configuration")
    if args.local:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        "scripts/ensure-images.ps1", "-CheckOnly"], cwd=ROOT, check=True)
    else:
        for tag in images:
            if not tag.startswith("fintech-market-source-"):
                docker("image", "pull", "--platform", "linux/amd64", tag)
        docker("compose", "build", "api-gateway", "web-frontend", "flink-jobmanager", "minio")
    arch = docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", *images, capture=True)
    if set(arch.splitlines()) != {"linux/amd64"}:
        raise SystemExit("Expected Linux x86-64 images")
    offline = out / "offline"
    offline.mkdir(parents=True)
    tar = offline / "images.tar"
    # Registry digests are not portable tags in a docker save/load archive.
    manifest = (ROOT / "docker-compose.yml").read_text(encoding="utf8")
    portable = []
    for image in images:
        if "@sha256:" in image:
            repo, digest = image.split("@sha256:")
            alias = "fintech-offline-" + repo.split("/")[-1].split(":")[0] + ":" + digest[:16]
            docker("image", "tag", image, alias)
            needle = next(line.strip() for line in manifest.splitlines() if line.strip().startswith("image:") and digest in line)
            manifest = manifest.replace(needle, "image: " + alias)
            portable.append(alias)
        else:
            portable.append(image)
    docker("image", "save", "-o", str(tar), *portable)
    with tar.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    (offline / "images.sha256").write_text(digest+"\n", encoding="ascii")
    for name in ("start.cmd", "docker-compose.yml", "scripts/load-offline.cmd",
                 "frontend/nginx.conf", "frontend/public", "data/reference",
                 "infra/mysql/init.sql", "infra/clickhouse/init.sql", "OFFLINE.md"):
        src, dest = ROOT / name, out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copyfile(src, dest)
    if args.include_raw:
        shutil.copytree(ROOT / "data/raw", out / "data/raw")
    if args.zip:
        with zipfile.ZipFile(str(out)+".zip", "x", compression=zipfile.ZIP_STORED) as archive:
            for path in sorted(out.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(out.parent))
    print("Packaged", len(images), "images at", out)


if __name__ == "__main__":
    main()
