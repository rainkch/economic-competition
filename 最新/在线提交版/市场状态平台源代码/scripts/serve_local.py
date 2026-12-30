"""Run the local dashboard without altering the Docker environment or rebinding an occupied port."""
from __future__ import annotations

import argparse
from contextlib import closing
import os
import socket
import sqlite3
import threading
import time
import webbrowser


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check", action="store_true", help="Check local dependencies and warehouse without starting a server")
    args = parser.parse_args()
    os.environ.update(STORAGE_MODE="local", API_GATEWAY_READ_REPLICA="0")
    # Keep the existing password hashes in this installation intact.
    for key in ("ADMIN_DEFAULT_PASSWORD", "ANALYST_DEFAULT_PASSWORD", "REDIS_HOST",
                "DATA_SERVICE_URL", "FEATURE_SERVICE_URL", "ALERT_SERVICE_URL"):
        os.environ.pop(key, None)
    from pipeline.database import DB_PATH
    from pipeline.model_upgrade import is_current
    from pipeline.portfolio import VERSION
    import uvicorn

    if not DB_PATH.is_file():
        raise SystemExit("未找到本机数仓。请先按 README 在空目录中导入赛题数据。")
    if not is_current(DB_PATH):
        raise SystemExit("模型版本或日期未对齐。请用 README 的副本升级流程校验，原有库尚未修改。")
    from services.api_gateway.main import app, _REACT_UI
    with closing(sqlite3.connect(DB_PATH.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        count, last = c.execute("SELECT count(*),max(trade_date) FROM ads_fusion_signal").fetchone()
    print(f"本机版 / {VERSION} / 截至 {last} / {count} 个融合信号 / " + ("React 工作台" if _REACT_UI else "独立工作台"),flush=True)
    if args.check:
        return
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError as e:
            raise SystemExit(f"本机端口 {args.port} 无法使用。可用 python -m scripts.serve_local --port 8877 另选端口。") from e
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=args.port,access_log=False))
        def open_after_ready():
            for _ in range(300):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(.2)
        if not args.no_browser:
            threading.Thread(target=open_after_ready,daemon=True).start()
        print("浏览器地址 " + url + "  |  在此窗口按 Ctrl+C 可结束服务。",flush=True)
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
