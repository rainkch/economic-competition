"""Prepare a source-only staging directory. Final video and application form are added separately."""
import argparse
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE = {"AGENT_HANDOFF.md", "scripts/rehearsal.html", "docs/VIDEO_GUIDE.pdf",
           "docs/VIDEO_GUIDE.html", "docs/VIDEO_REHEARSAL.html", "docs/DEMO_SCRIPT_AND_QA.md"}
CODE = {".py", ".cmd", ".ps1", ".java", ".sh", ".md", ".sql", ".js", ".jsx",
        ".css", ".html", ".jmx", ".yml", ".ini"}
EXACT = {".gitignore", ".gitattributes", ".dockerignore", ".env.example",
         "frontend/.dockerignore", "frontend/package.json", "frontend/package-lock.json",
         "frontend/nginx.conf", "services/requirements.txt"}


def allowed(name):
    p = Path(name)
    if name in EXCLUDE or name.startswith(("data/", "frontend/public/vendor/", "offline/")):
        return False
    if name.startswith("docs/"):
        return (name in {"docs/PRODUCT_FULL_REPORT.pdf", "docs/COMPETITION_SUBMISSION_REPORT.pdf",
                         "docs/BONUS_REPORTS.pdf", "docs/verification.json", "docs/latest_load_test.json"}
                or p.suffix == ".md" or (name.startswith("docs/screenshots/") and p.suffix == ".png"))
    return name in EXACT or p.name == "Dockerfile" or p.suffix in CODE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    dest = args.destination.resolve()
    if dest.exists() or ROOT in dest.parents or Path(str(dest)+".zip").exists():
        parser.error("Use a new destination outside the repository")
    listing = subprocess.check_output(["git","ls-files","-z","--cached","--others","--exclude-standard"],
                                       cwd=ROOT).decode("utf8").split("\0")
    files = [f for f in listing if f and allowed(f) and (ROOT / f).is_file()]
    for required in ["start.cmd","docker-compose.yml","scripts/load-offline.cmd",
                     "services/Dockerfile","flink/Dockerfile","infra/minio/Dockerfile",
                     "frontend/Dockerfile","docs/PRODUCT_FULL_REPORT.pdf"]:
        if required not in files:
            raise SystemExit("Missing " + required)
    for name in files:
        p = dest / name
        p.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT / name,p)
    (dest/"data/reference").mkdir(parents=True)
    # Original response bytes from FRED, used by the official period model.
    rates = ROOT / "data/reference/rates.csv"
    if not rates.read_bytes().decode("utf-8-sig").splitlines()[0] == "observation_date,DGS3MO":
        raise ValueError("Expected the original raw FRED DGS3MO series")
    shutil.copyfile(rates, dest/"data/reference/rates.csv")
    (dest/"data/reference/README.md").write_text(
        "rates.csv 是原始公开利率序列，来源 https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO ，用于计算美国期限利差和超额夏普。下载逻辑见 pipeline/refresh_market_sources.py 的 update_sources，直接保存响应原文。此处不附清洗行情、特征表和扩展市场快照。原始赛题数据放在同级 raw 目录。"
        "可选外部数据见 pipeline/refresh_market_sources.py、pipeline/market_layers.py 和 docs/EXTERNAL_DATA_VALIDATION.md。"
        "缺少外部数据时不复现扩展行情和波动率对照。\n",encoding="utf8")
    with zipfile.ZipFile(str(dest)+".zip","x",zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dest.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(dest.parent))
    print("Source and reports only:",len(files)+2,"files. Add video and team form separately.")


if __name__ == "__main__":
    main()
