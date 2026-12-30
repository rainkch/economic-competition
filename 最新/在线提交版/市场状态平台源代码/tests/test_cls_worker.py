"""Offline regression tests for retries, process cleanup, shared results and recovery."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import time

import pytest

from pipeline import external_opensource as external


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch):
    monkeypatch.setattr(external, "_cls_frame", None)
    monkeypatch.setattr(external, "_cls_next_attempt", 0.0)
    monkeypatch.setattr(external, "_cls_live_cache", {"ts": 0.0, "items": []})


def test_worker_timeout_reaps_process_and_returns_fallback(tmp_path, monkeypatch):
    worker = tmp_path / "wait forever.py"
    worker.write_text("import time\ntime.sleep(45)\n", encoding="utf-8")
    monkeypatch.setattr(external, "_CLS_WORKER", worker)
    monkeypatch.setattr(external, "_CLS_TIMEOUT", 0.4)
    children = []
    popen = subprocess.Popen

    def track(*args, **kwargs):
        process = popen(*args, **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(external.subprocess, "Popen", track)
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        external._get_cls_frame()
    assert len(children) == 1 and children[0].poll() is not None
    reply = external.fetch_live_cls_corpus()
    assert reply["status"] == "OFFLINE_FALLBACK" and not reply["items"]
    assert time.monotonic() - start < 4.0 and len(children) == 1


def test_success_shares_one_fetch_and_preserves_dates(tmp_path, monkeypatch):
    # A local stub exercises the actual worker's UTF-8 wire format without a network request.
    (tmp_path / "akshare.py").write_text(
        "import pandas as pd\nfrom datetime import date, time\n"
        "def stock_news_global_cls():\n"
        "    print('provider progress')\n"
        "    return pd.DataFrame([{'标题':'市场快讯','内容':'黄金市场成交量上升',"
        "'发布日期':date(2026,4,12),'发布时间':time(9,10,11)}])\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(external, "_CLS_TIMEOUT", 12.0)
    calls = []
    run = subprocess.run

    def observe(*args, **kwargs):
        calls.append(1)
        return run(*args, **kwargs)

    monkeypatch.setattr(external.subprocess, "run", observe)
    with ThreadPoolExecutor(max_workers=4) as clients:
        results = list(clients.map(lambda _: external._get_cls_frame(), range(4)))
    results[0].iloc[0, 0] = "changed"
    assert results[1].iloc[0, 0] == "市场快讯"
    assert external._fetch_akshare_cls_sync()["status"] == "LIVE"
    reply = external.fetch_live_cls_corpus(keyword="黄金")
    assert reply["status"] == "LIVE" and reply["total"] == 1
    assert reply["items"][0]["publish_date"] == "2026-04-12 09:10:11"
    assert len(calls) == 1


def test_malformed_reply_and_recovery(tmp_path, monkeypatch):
    worker = tmp_path / "reader.py"
    worker.write_text("print('bad payload')\n", encoding="utf-8")
    monkeypatch.setattr(external, "_CLS_WORKER", worker)
    assert external.fetch_live_cls_corpus()["status"] == "OFFLINE_FALLBACK"
    worker.write_text("""print('{"columns":["title","content"],"data":[["A","B"]]}')\n""", encoding="utf-8")
    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        external._get_cls_frame()
    monkeypatch.setattr(external, "_cls_next_attempt", 0.0)
    assert external._get_cls_frame().iloc[0].tolist() == ["A", "B"]
