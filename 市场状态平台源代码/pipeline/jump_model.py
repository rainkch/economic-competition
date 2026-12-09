"""Statistical Jump Model (Bemporad et al., 2018 / Nystrup et al., 2020) & Structural Change-Point Detection.

Implements the exact L0 jump-penalized regime-switching model widely used in institutional
quantitative asset allocation, plus optional `ruptures` PELT breakpoint detection.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
from sklearn.cluster import KMeans


class StatisticalJumpModel:
    """Coordinate-descent + Viterbi DP Statistical Jump Model with causal online inference."""

    def __init__(self, n_states: int = 4, jump_penalty: float = 18.0, max_iter: int = 15, random_state: int = 42):
        self.n_states = n_states
        self.jump_penalty = jump_penalty
        self.max_iter = max_iter
        self.random_state = random_state
        self.centroids_: Optional[np.ndarray] = None

    def _viterbi_dp(self, X: np.ndarray, centroids: np.ndarray) -> np.ndarray:
        """Exact Viterbi DP minimizing sum_t 0.5*||x_t - mu_{s_t}||^2 + lambda * I(s_t != s_{t-1})."""
        T = X.shape[0]
        K = self.n_states
        # Loss matrix L[t, k] = 0.5 * ||x_t - mu_k||^2
        diff = X[:, None, :] - centroids[None, :, :]
        loss = 0.5 * np.sum(diff * diff, axis=2)

        dp = np.zeros((T, K), dtype=np.float64)
        ptr = np.zeros((T, K), dtype=np.int32)
        dp[0] = loss[0]

        pen = self.jump_penalty
        eye_mask = 1.0 - np.eye(K)
        pen_mat = pen * eye_mask  # (K, K): pen_mat[prev, curr]

        for t in range(1, T):
            # costs[prev, curr] = dp[t-1, prev] + pen_mat[prev, curr]
            costs = dp[t - 1, :, None] + pen_mat
            best_prev = np.argmin(costs, axis=0)
            dp[t] = loss[t] + costs[best_prev, np.arange(K)]
            ptr[t] = best_prev

        states = np.zeros(T, dtype=np.int32)
        states[-1] = int(np.argmin(dp[-1]))
        for t in range(T - 2, -1, -1):
            states[t] = ptr[t + 1, states[t + 1]]
        return states

    def fit(self, X: np.ndarray) -> "StatisticalJumpModel":
        km = KMeans(n_clusters=self.n_states, n_init=10, random_state=self.random_state)
        km.fit(X)
        centroids = km.cluster_centers_.copy()
        prev_states = None

        for _ in range(self.max_iter):
            states = self._viterbi_dp(X, centroids)
            if prev_states is not None and np.array_equal(states, prev_states):
                break
            prev_states = states
            for k in range(self.n_states):
                mask = states == k
                if np.any(mask):
                    centroids[k] = X[mask].mean(axis=0)

        self.centroids_ = centroids
        return self

    def predict_causal(self, X: np.ndarray) -> np.ndarray:
        """Strictly causal online inference (zero lookahead!) via forward DP cost tracking."""
        if self.centroids_ is None:
            raise RuntimeError("Model must be fitted before calling predict_causal.")
        T = X.shape[0]
        K = self.n_states
        diff = X[:, None, :] - self.centroids_[None, :, :]
        loss = 0.5 * np.sum(diff * diff, axis=2)

        pen_mat = self.jump_penalty * (1.0 - np.eye(K))
        v = loss[0].copy()
        states = np.zeros(T, dtype=np.int32)
        states[0] = int(np.argmin(v))

        for t in range(1, T):
            v = loss[t] + np.min(v[:, None] + pen_mat, axis=0)
            # Re-center running DP value to avoid float overflow over long horizons
            v -= v.min()
            states[t] = int(np.argmin(v))
        return states


def detect_structural_breakpoints(dates: List[str], values: np.ndarray, n_bkps: int = 6) -> List[Dict[str, str]]:
    """Detect major historical regime structural breakpoints using `ruptures` (Binseg) with fallback."""
    arr = np.asarray(values, dtype=np.float64)
    if len(arr) < 100:
        return []
    # Downsample weekly for fast, macro-relevant structural break detection
    step = 5
    sub = arr[::step]
    sub_dates = dates[::step]
    try:
        import ruptures as rpt

        algo = rpt.Binseg(model="rbf", min_size=26).fit(sub.reshape(-1, 1))
        bkps = algo.predict(n_bkps=n_bkps)[:-1]  # drop final index == len(sub)
        return [
            {"date": sub_dates[idx], "method": "ruptures.Binseg(rbf)", "value": round(float(sub[idx]), 4)}
            for idx in bkps
            if 0 <= idx < len(sub_dates)
        ]
    except Exception:
        # Pure-NumPy fallback: top local volatility-shift peaks
        diff_abs = np.abs(np.diff(sub, prepend=sub[0]))
        top_idx = sorted(np.argsort(diff_abs)[-n_bkps:].tolist())
        return [
            {"date": sub_dates[idx], "method": "numpy_shift_fallback", "value": round(float(sub[idx]), 4)}
            for idx in top_idx
        ]
