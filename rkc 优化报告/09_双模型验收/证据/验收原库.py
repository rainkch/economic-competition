from pathlib import Path
import json,sqlite3,os
base=Path(__file__).parent
with sqlite3.connect(Path(os.environ["LOCAL_DB_PATH"]).as_uri()+"?mode=ro",uri=True) as c:
    actual=json.loads(c.execute("SELECT payload_json FROM ads_model_diagnostics WHERE diag_key='quadrant'").fetchone()[0])
    prior=json.loads((base/"全样本复算.json").read_text(encoding="utf-8-sig"))
    assert all(actual[k]==v for k,v in prior.items())
    for k in range(4):
        m=actual["correlation"]["by_regime"][f"regime_{k}"]
        assert len(m)==9 and all(m[i][i]==1 for i in range(9)) and m==[list(row) for row in zip(*m)]
    assert c.execute("SELECT count(*),min(trade_date),max(trade_date) FROM ads_quadrant_daily").fetchone()==(6552,"2005-01-03","2026-04-30")
    (base/"双模型诊断.json").write_text(json.dumps(actual,ensure_ascii=False),encoding="utf-8")
    print("6552 行、全部摘要、4 张相关性矩阵核对通过")

