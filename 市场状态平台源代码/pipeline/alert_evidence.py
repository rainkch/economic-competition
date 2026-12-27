"""Time-sliced alert evidence. Count overlapping days and distinct signal runs separately."""
import numpy as np
import pandas as pd

from pipeline.market_layers import block_indices


def forward_loss(level, horizon=20):
    # A partial tail must not masquerade as a negative example.
    return level.shift(-1).rolling(horizon, min_periods=horizon).min().shift(1 - horizon) / level - 1.0


def alert_evidence(level, signals):
    """Validate a panel within its own boundaries, including all denominators and censoring."""
    future = forward_loss(level)
    eligible = future.notna().to_numpy()
    hits = future.le(-.03).to_numpy()
    total = int(eligible.sum())
    base = float(hits.sum() / total) if total else None
    if not len(level):
        return {}
    drawdowns = level / level.rolling(20, min_periods=20).max() - 1
    episodes = []
    for pos in np.flatnonzero((drawdowns.le(-.05) & drawdowns.shift().gt(-.05)).to_numpy()):
        if pos >= 10 and (not episodes or pos - episodes[-1] > 20):
            episodes.append(pos)
    idx = block_indices(len(level), np.random.default_rng(123))
    sampled_base = hits[idx].sum(axis=1) / np.maximum(eligible[idx].sum(axis=1), 1)
    result = {}
    for label, signal in signals.items():
        flag = signal.reindex(level.index, fill_value=False).fillna(False).to_numpy(dtype=bool)
        active = flag & eligible
        triggered = int(active.sum())
        count = int((active & hits).sum())
        precision = count / triggered if triggered else None
        starts = active & ~np.r_[False, active[:-1]]
        # Same definition of 20-date labels for both day-level and first-alert hit rates.
        run_count = int(starts.sum())
        sample_count = active[idx].sum(axis=1)
        usable = (sample_count > 0) & (sampled_base > 0)
        ci = None
        if usable.sum() >= 200 and run_count > 1:
            ratio = (active & hits)[idx].sum(axis=1)[usable] / sample_count[usable] / sampled_base[usable]
            ci = np.quantile(ratio, [.025, .975]).round(3).tolist()
        leads = []
        for pos in episodes:
            lead = np.flatnonzero(flag[pos - 10:pos])
            if len(lead):
                leads.append(10 - int(lead[0]))
        result[label] = {
            "eligible": total, "base_hits": int(hits.sum()), "triggers": triggered, "hits": count,
            "censored_triggers": int((flag & ~eligible).sum()),
            "base_rate": round(base, 6) if total else None,
            "precision": round(precision, 6) if triggered else None,
            "lift": round(precision / base, 3) if triggered and base else None,
            "lift_ci": ci, "signal_runs": run_count, "run_hits": int((starts & hits).sum()),
            "episodes": len(episodes), "early_warnings": len(leads),
            "median_lead": float(np.median(leads)) if leads else None,
            "start": str(level.index[0].date()),
            "last_evaluable": str(level.index[np.flatnonzero(eligible)[-1]].date()) if total else None,
        }
    return result
