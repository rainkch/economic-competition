"""Summarize completed JMeter CSV JTLs and all paired 120-thread bursts (standard library)."""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import datetime, timezone, timedelta
import gzip
import json
import math
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1] / "docs" / "evidence"
RUNS = ("reference", "final", "stdref", "standard")


def summarize_jtl(path: Path):
    groups = defaultdict(list)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            groups["all"].append(row)
            groups[row["label"]].append(row)

    def group(rows):
        elapsed=sorted(int(row["elapsed"]) for row in rows)
        return {
            "requests":len(rows), "failed":sum(r["success"]!="true" or r["responseCode"]!="200" for r in rows),
            "active":max(int(r["allThreads"]) for r in rows),
            **{f"p{p}":elapsed[math.ceil(len(elapsed)*p/100)-1] for p in (50,95,99)},
            "max":max(elapsed),"under_50":sum(v<50 for v in elapsed),
        }

    rows=groups["all"]
    if not rows:
        raise ValueError(f"Empty JTL: {path.name}")
    start=min(int(r["timeStamp"]) for r in rows)
    end=max(int(r["timeStamp"])+int(r["elapsed"]) for r in rows)
    out={name: group(items) for name,items in groups.items()}
    out["duration_s"]=(end-start)/1000
    out["start"]=datetime.fromtimestamp(start/1000,timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    out["rps"]=round(len(rows)/out["duration_s"],2)
    return out


def summarize_batch(root, tag):
    rows=[]
    for p in sorted(root.glob(tag+"-burst*.json")):
        doc=json.loads(p.read_text(encoding="utf8"))
        if (doc["users"],doc["rounds_per_user"],doc["interval_ms"]) != (120,25,200):
            raise ValueError(f"Different workload in {p.name}")
        s=doc["overall"]
        rows.append({
            "file":p.name, "ok":s["ok"], "total":s["total"],"under_50":s["under_target"],
            **{p:round(s["client_"+p],4) for p in ("p50","p95","p99")},
            "passed":doc["passed"], "by_endpoint":{k:round(r["client_p95"],4) for k,r in doc["endpoints"].items()},
        })
    if not rows:
        raise ValueError(f"Missing burst runs: {tag}")
    return {
        "rounds":rows,"median_p95":statistics.median(r["p95"] for r in rows),
        "passed_rounds":sum(r["passed"] for r in rows),
        **{name:sum(r[name] for r in rows) for name in ("total","ok","under_50")},
    }


def build(root=ROOT):
    summary={"measurement":"Windows AMD64, local SQLite, one Uvicorn worker, 120 users, loopback",
             "http":{"reference":"h11 base gateway","final":"h11 revised",
                     "stdref":"httptools base gateway","standard":"httptools revised"},
             "jmeter":{}, "burst":{}}
    for tag in RUNS:
        summary["jmeter"][tag]=summarize_jtl(root/(tag+".jtl.gz"))
        summary["burst"][tag]=summarize_batch(root,tag)
        if (summary["jmeter"][tag]["all"]["requests"]!=12000 or
                len(summary["burst"][tag]["rounds"])!=5):
            raise ValueError("Expected one complete JMeter file and five matched rounds")
    summary["realtime"]=json.loads((root/"websocket.json").read_text(encoding="utf-8"))["summary"]
    summary["shell"]=json.loads((root/"shell-check.json").read_text(encoding="utf-8"))
    summary["ui"]=json.loads((root/"ui-check.json").read_text(encoding="utf-8"))
    return summary


if __name__ == "__main__":
    if len(sys.argv)>1:
        print(json.dumps(summarize_jtl(Path(sys.argv[1])),indent=2))
    else:
        path=ROOT/"benchmark-summary.json"
        path.write_text(json.dumps(build(),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(path)
