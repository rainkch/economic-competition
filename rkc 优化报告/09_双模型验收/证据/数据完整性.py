import hashlib, json, sqlite3, os
from pathlib import Path
db=Path(os.environ["LOCAL_DB_PATH"])
with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as c:
    digest=hashlib.sha256()
    count=0
    for row in c.execute("SELECT * FROM ads_market_regime ORDER BY trade_date, model_version"):
        digest.update(repr(row).encode())
        count+=1
    print(json.dumps(dict(gmm_rows=count,gmm_sha256=digest.hexdigest(), prices=c.execute("SELECT COUNT(*) FROM dwd_asset_price").fetchone()[0],other_alerts=c.execute("SELECT COUNT(*) FROM alert_event WHERE rule_code <> 'R_QUADRANT_STAGFLATION'").fetchone()[0])))

