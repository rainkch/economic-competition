"""One-shot AKShare adapter. The parent enforces the deadline and reaps this process."""
from contextlib import redirect_stdout
import sys


def main():
    with redirect_stdout(sys.stderr):
        import akshare as ak

        frame = ak.stock_news_global_cls()
        if frame is None or frame.empty:
            raise ValueError("Empty CLS response")
        # Only the first 80 rows are used by the dashboard. Preserve displayed dates and times.
        rows = frame.head(80).astype(object)
        rows = rows.where(rows.notna(), "").astype(str)
        payload = rows.to_json(orient="split", index=False, force_ascii=False)
    sys.stdout.buffer.write(payload.encode("utf-8"))


if __name__ == "__main__":
    main()
