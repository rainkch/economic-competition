"""Paired circular block resampling of aligned predictions. Saves only aggregates, never raw text."""
from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
from scipy.stats import rankdata
from sklearn.metrics import roc_auc_score

PAIRS = [("text","structured"),("full","text"),("full","matched_no_m5"),("full","price")]


def paired_auc(y, scores, trials=2000, seed=42, pairs=PAIRS):
    if not y.index.equals(scores.index) or scores.isna().to_numpy().any() or not y.isin([0,1]).all():
        raise ValueError("Expected identical complete OOS observations")
    n=len(y)
    if n<60 or y.nunique()!=2:
        raise ValueError("Need at least 60 observations and both outcomes")
    labels=y.to_numpy(dtype=float)
    base={k:float(roc_auc_score(labels, scores[k])) for k in scores}
    out={"seed":seed,"trials":trials,"n":n,"positive":int(labels.sum()),"auc":base,
         "from":str(y.index[0])[:10],"to":str(y.index[-1])[:10],"blocks":{},
         "scope":"fixed OOS predictions; paired circular block percentile intervals; no refitting"}
    for size in [20,60]:
        rng=np.random.default_rng(seed)
        values={k:[] for k in scores}
        for i in range(0,trials,64):
            starts=rng.integers(n,size=(min(trials-i,64),(n+size-1)//size))
            idx=((starts[:,:,None]+np.arange(size))%n).reshape(len(starts),-1)[:,:n]
            sampled=labels[idx]
            pos=sampled.sum(axis=1)
            denominator=pos*(n-pos)
            keep=denominator>0
            for name in scores:
                ranks=rankdata(scores[name].to_numpy()[idx],method="average",axis=1)
                u=(ranks*sampled).sum(axis=1)-pos*(pos+1)/2
                values[name].extend(u[keep]/denominator[keep])
        summary={}
        for k,ref in pairs:
            diffs=np.array(values[k])-np.array(values[ref])
            if not len(diffs):
                raise ValueError("No valid paired samples")
            summary[k+"-"+ref]={"delta":round(base[k]-base[ref],6),
                                 "ci95":np.quantile(diffs,[.025,.975]).round(6).tolist(),
                                 "valid":len(diffs)}
        out["blocks"][str(size)]=summary
    return out


def main():
    from pipeline.multimodal_ablation import run_multimodal_ablation_pipeline
    parser=ArgumentParser()
    parser.add_argument("--output",type=Path,default=Path(__file__).resolve().parents[1]/"docs/evidence/auc-paired.json")
    args=parser.parse_args()
    result={}
    mm=run_multimodal_ablation_pipeline(persist=False,audit=lambda y, frame: result.update(paired_auc(y,frame)))
    assert round(result["auc"]["full"],4)==mm["fusion_oos_auc"]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result["blocks"],ensure_ascii=False))


if __name__=="__main__":
    main()
