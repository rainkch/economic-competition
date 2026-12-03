"""Historical execution and risk-alert checks on observed U.S. sessions."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.covariance import LedoitWolf
from sklearn.metrics import accuracy_score
from lightgbm import LGBMClassifier

from pipeline.feature_regime import ALLOC_WEIGHTS, FEATURE_REGISTRY, build_feature_matrix


def estimated_weights(ret, ids, train, prior):
    # Estimate next-session returns conditional on the signal, using training outcomes only.
    result=[]
    for k in range(4):
        r=ret.loc[train & ids.shift().eq(k)]
        if len(r)<40:
            result.append(prior[k])
            continue
        mu=.25*r.mean().to_numpy()+.75*ret.loc[train].mean().to_numpy()
        cov=LedoitWolf().fit(r).covariance_
        opt=minimize(lambda w: float(252*(4*w@cov@w-mu@w)),prior[k],
                     bounds=[(0,.65)]*len(mu),constraints=[{"type":"eq","fun":lambda w:w.sum()-1}],
                     method="SLSQP",options={"ftol":1e-10})
        if not opt.success: raise ValueError(opt.message)
        result.append(opt.x)
    return np.array(result)


def evaluate(conn, regimes, us_days, risk, t_bill, bootstrap):
    feats,panel=build_feature_matrix(conn)
    days=us_days.intersection(feats.index)
    # Carry the latest available foreign close onto the U.S. observation calendar.
    px=panel.ffill().reindex(days)
    ret=pd.DataFrame({"沪深300":px["沪深300"].pct_change(),"标普500":px["标普500"].pct_change(),
                      "COMEX黄金":px["COMEX黄金期货"].pct_change(),"中债10Y":-.08*px["中国10年国债收益率"].diff(),
                      "美债10Y":-.08*px["美国10年期国债收益率"].diff()},index=days).dropna()
    dates=ret.index
    f=feats.loc[dates]
    gmm=regimes.loc[dates]
    rule=pd.Series(np.select([f.spx_vol20>.25,f.us10y_chg20>.25,f.spx_ret20>.02],[3,2,0],default=1),index=dates)
    train=dates<pd.Timestamp("2022-01-01")
    rf=t_bill.reindex(dates,method="ffill").shift()/100
    # Accrue risk-free interest over elapsed calendar days, including weekends.
    rf=(1+rf)**(dates.to_series().diff().dt.days/365)-1
    prior=np.array([[ALLOC_WEIGHTS[k][asset] for asset in ret] for k in range(4)])
    fitted=estimated_weights(ret,rule,train,prior)
    allocations={"GMM画像配置":prior[gmm],"阈值规则配置":prior[rule],"训练期估计配置":fitted[rule],
                 "固定60/40":np.tile([.3,.3,0,.2,.2],(len(dates),1))}
    oos=dates[~train]
    idx=bootstrap(len(oos),np.random.default_rng(42))
    comparisons=[]
    boot={}
    for name,allocation in allocations.items():
        w=pd.DataFrame(allocation,index=dates,columns=ret.columns).shift()
        # Daily rebalancing includes drift in weights from the preceding session's returns.
        post=w*(1+ret)
        post=post.div(post.sum(axis=1),axis=0)
        turnover=(w-post.shift()).abs().sum(axis=1)*.5
        gross=(w*ret).sum(axis=1)
        for bps in (5,10,20):
            net=(gross-turnover*bps/10000).loc[oos]
            excess=(net-rf.loc[oos]).to_numpy()
            assert np.isfinite(excess).all()
            sharpe=excess.mean()/excess.std(ddof=1)*np.sqrt(252)
            nav=(1+net).cumprod()
            comparisons.append({"model":name,"bps":bps,"sharpe":round(sharpe,3),
                                "annual_pct":round((nav.iloc[-1]**(252/len(nav))-1)*100,2),
                                "drawdown_pct":round((nav/np.maximum(nav.cummax(),1)-1).min()*100,2)})
            if bps==10:
                sample=excess[idx]
                boot[name]=sample.mean(axis=1)/sample.std(axis=1,ddof=1)*np.sqrt(252)
    delta=boot["阈值规则配置"]-boot["GMM画像配置"]
    p=px["标普500"]
    fwd=pd.concat([p.shift(-i) for i in range(1,21)],axis=1).min(axis=1,skipna=False)/p-1
    valid=fwd.loc[oos].dropna()
    hit=valid.le(-.03)
    base=hit.mean()
    stress=p.div(p.rolling(20).max()).sub(1)
    cross=np.flatnonzero((stress.le(-.05)&stress.shift().gt(-.05)).to_numpy())
    starts=[]
    last=-21
    for pos in cross:
        if pos-last<=20: continue
        last=pos
        if pos>=10 and days[pos-10]>=oos[0]: starts.append(pos)
    signals={"VIX滚动分位≥75%":risk.vix_percentile.ge(.75),"期限倒挂":risk.vix_term_slope.gt(0),
             "VIX≥30":risk.vix.ge(30),"历史波动率滚动分位≥75%":risk.rv20.rolling(756,min_periods=504).rank(pct=True).ge(.75)}
    alerts=[]
    for label,signal in signals.items():
        flag=signal.loc[valid.index]
        prec=hit[flag].mean()
        leads=[]
        for pos in starts:
            observed=np.flatnonzero(signal.loc[days[pos-10:pos]].to_numpy())
            if len(observed): leads.append(10-int(observed[0]))
        alerts.append({"signal":label,"days":int(flag.sum()),"hits":int(hit[flag].sum()),
                       "base_rate":round(base,4),"precision":round(prec,4),"lift":round(prec/base,3),
                       "events":len(starts),"warned":len(leads),"median_lead":float(np.median(leads)) if leads else None})
    # Predict the historical GMM labels; permute groups together in 20-session blocks on held-out data.
    surrogate=LGBMClassifier(n_estimators=100,max_depth=4,random_state=42,verbosity=-1,n_jobs=1)
    surrogate.fit(f.loc[train],gmm.loc[train])
    test=f.loc[oos]
    baseline=accuracy_score(gmm.loc[oos],surrogate.predict(test))
    groups={key:group for key,_,group,_ in FEATURE_REGISTRY}
    groups["cn_us_spread_chg20"]="spread"
    impacts={}
    rng=np.random.default_rng(123)
    blocks=np.array_split(np.arange(len(test)),int(np.ceil(len(test)/20)))
    for group in sorted(set(groups.values())):
        cols=[c for c in test if groups.get(c)==group]
        scores=[]
        for _ in range(6):
            order=np.concatenate([blocks[i] for i in rng.permutation(len(blocks))])
            changed=test.copy()
            changed[cols]=test[cols].to_numpy()[order]
            scores.append(baseline-accuracy_score(gmm.loc[oos],surrogate.predict(changed)))
        impacts[group]=round(float(np.mean(scores))*100,2)
    return {"start":str(oos[0].date()),"end":str(oos[-1].date()),"n":len(oos),"comparison":comparisons,
            "rule_minus_gmm_ci":np.quantile(delta,[.025,.975]).round(3).tolist(),
            "asset_order":list(ret.columns),"estimated_weights":fitted.round(4).tolist(),
            "group_accuracy_drop_pp":impacts,"alerts":alerts}

