"""Dixon–Coles score distributions and coherent probability calibration."""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit
from scipy.stats import poisson


def score_matrix(home: float, away: float, rho: float, config: dict) -> np.ndarray:
    """Apply the four-cell low-score correction, preserving positive probability mass."""
    if not np.isfinite([home, away, rho]).all() or min(home, away) <= 0:
        raise ValueError("Positive finite goal rates required")
    epsilon = config["epsilon"]
    limit = max(config["min_grid_goals"], int(poisson.ppf(1 - config["tail_tolerance"] / 2, max(home, away)) + 1))
    if limit > config["max_grid_goals"]:
        raise ValueError("Score grid would discard excessive probability mass")
    # The support constraints are fixture-specific; do not clip negative cells after construction.
    lower = max(-1 / home, -1 / away) + epsilon
    upper = min(1 / (home * away), 1) - epsilon
    effective = float(np.clip(rho, lower, upper))
    matrix = np.outer(poisson.pmf(np.arange(limit + 1), home), poisson.pmf(np.arange(limit + 1), away))
    matrix[0, 0] *= 1 - home * away * effective
    matrix[0, 1] *= 1 + home * effective
    matrix[1, 0] *= 1 + away * effective
    matrix[1, 1] *= 1 - effective
    if matrix.min() < 0 or matrix.sum() <= 0:
        raise ValueError("Invalid Dixon–Coles distribution")
    return matrix / matrix.sum()


def summary(matrix: np.ndarray) -> dict:
    """Derive all quantities from one joint distribution, including goal means and CS."""
    goals = np.arange(len(matrix))
    win, draw, loss = float(np.tril(matrix, -1).sum()), float(np.trace(matrix)), float(np.triu(matrix, 1).sum())
    return {"home_xg": float((matrix.sum(axis=1) * goals).sum()), "away_xg": float((matrix.sum(axis=0) * goals).sum()),
            "home_cs": float(matrix[:, 0].sum()), "away_cs": float(matrix[0, :].sum()),
            "home_win": win, "draw": draw, "away_win": loss,
            "home_expected_points": 3 * win + draw, "away_expected_points": 3 * loss + draw}


def calibrator(probabilities: list[float], outcomes: list[int], config: dict, epsilon: float) -> dict:
    """Regularised Platt scaling; small samples explicitly retain the identity mapping."""
    counts = [outcomes.count(0), outcomes.count(1)]
    if len(outcomes) < config["min_observations"] or min(counts, default=0) < config["min_class_count"]:
        return {"slope": 1., "intercept": 0., "observations": len(outcomes), "status": "identity: insufficient earlier OOS observations"}
    x, y = logit(np.clip(probabilities, epsilon, 1 - epsilon)), np.asarray(outcomes)
    def objective(theta):
        z = theta[0] * x + theta[1]
        return float(np.sum(np.logaddexp(0, z) - y * z) + config["ridge"] * ((theta[0] - 1) ** 2 + theta[1] ** 2) / 2)
    fit = minimize(objective, [1., 0.], method="L-BFGS-B", bounds=[(0., None), (None, None)])
    if not fit.success:
        raise RuntimeError("Platt fit did not converge")
    return {"slope": float(fit.x[0]), "intercept": float(fit.x[1]), "observations": len(outcomes), "status": "earlier OOS predictions only"}


def calibrated(matrix: np.ndarray, fitted: dict, config: dict) -> np.ndarray:
    """IPF reconciles both calibrated CS margins with the score matrix and all derived outputs."""
    result = matrix.copy()
    s = summary(result)
    target = [float(expit(fitted["slope"] * logit(np.clip(s[key], config["epsilon"], 1 - config["epsilon"])) + fitted["intercept"])) for key in ("away_cs", "home_cs")]
    target = np.clip(target, config["epsilon"], 1 - config["epsilon"])
    for _ in range(config["ipf_iterations"]):
        result[0, :] *= target[0] / result[0, :].sum()
        result[1:, :] *= (1 - target[0]) / result[1:, :].sum()
        result[:, 0] *= target[1] / result[:, 0].sum()
        result[:, 1:] *= (1 - target[1]) / result[:, 1:].sum()
        if max(abs(result[0, :].sum() - target[0]), abs(result[:, 0].sum() - target[1])) < config["ipf_tolerance"]:
            return result / result.sum()
    raise RuntimeError("CS margin reconciliation did not converge")


def band(value: float, thresholds: list[float]) -> int:
    """Absolute 1–5 label; boundary equality belongs to the easier band."""
    return next((i + 1 for i, cutoff in enumerate(thresholds) if value >= cutoff), 5)
