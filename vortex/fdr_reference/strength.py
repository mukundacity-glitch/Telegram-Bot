"""Time-decayed Bayesian MAP attack/defence strengths with venue shrinkage."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from scipy.optimize import minimize, minimize_scalar

from .temporal import training_rows, instant


@dataclass
class Strength:
    """MAP parameters and a conditional Laplace covariance, not measured predictive coverage."""
    ids: list[int]
    theta: np.ndarray
    covariance: np.ndarray
    rho: float
    counts: dict[int, float]
    config: dict

    def design(self, home: int, away: int) -> np.ndarray:
        """Separate home/away attack and defensive weakness coefficients."""
        n = len(self.ids)
        x = np.zeros((2, 2 + 4 * n))
        x[0, 0], x[1, 1] = 1, 1
        index = {tid: i for i, tid in enumerate(self.ids)}
        if home in index:
            i = index[home]
            x[0, 2 + i], x[1, 2 + 3 * n + i] = 1, 1
        if away in index:
            i = index[away]
            x[1, 2 + n + i], x[0, 2 + 2 * n + i] = 1, 1
        return x

    def rates(self, home: int, away: int) -> np.ndarray:
        """Return raw goal rates before availability, market and calibration adjustments."""
        return np.exp(self.design(home, away) @ self.theta)


def fit(records: list[dict], cutoff: datetime, team_ids: list[int], config: dict, season: str) -> Strength:
    """Fit exclusively on evidence safely completed before cutoff; xG missingness uses goals."""
    cutoff = instant(cutoff)
    records = training_rows(records,cutoff)
    history = [r for r in records if datetime.fromisoformat(r["kickoff"]) + timedelta(hours=config["completion_buffer_hours"]) < cutoff]
    ids = sorted(set(team_ids) | {r[side] for r in history for side in ("home", "away")})
    n = len(ids)
    theta0 = np.zeros(2 + 4 * n)
    theta0[:2] = np.log([config["home_goals_prior"], config["away_goals_prior"]])
    prior_teams = {r[side] for r in history if r["season"] != season for side in ("home", "away")}
    for i, tid in enumerate(ids):
        if tid in team_ids and tid not in prior_teams:
            theta0[2 + i] = theta0[2 + n + i] = np.log(config["promoted_attack"])
            theta0[2 + 2 * n + i] = theta0[2 + 3 * n + i] = np.log(config["promoted_defence_weakness"])
    state = Strength(ids, theta0.copy(), np.eye(len(theta0)), 0., {}, config)
    precision = np.diag([config["intercept_prior_matches"]] * 2 + [config["ridge"]] * (4 * n))
    for i in range(n):
        for a, b in ((2 + i, 2 + n + i), (2 + 2 * n + i, 2 + 3 * n + i)):
            precision[a, a] += config["venue_ridge"]
            precision[b, b] += config["venue_ridge"]
            precision[a, b] -= config["venue_ridge"]
            precision[b, a] -= config["venue_ridge"]
    if not history:
        state.covariance = np.linalg.inv(precision)
        return state
    design, response, weights, actual = [], [], [], []
    for r in history:
        age = (cutoff - datetime.fromisoformat(r["kickoff"])).total_seconds() / 86400
        weight = 0.5 ** (age / config["half_life_days"])
        if r["red_card"]:
            weight *= config["red_card_weight"]
        design.extend(state.design(r["home"], r["away"]))
        for side in ("home", "away"):
            goals, xg = r[side + "_goals"], r[side + "_xg"]
            response.append(goals if xg is None else config["xg_weight"] * xg + (1 - config["xg_weight"]) * goals)
            actual.append(goals)
            weights.append(weight)
            if r["season"] == season:
                state.counts[r[side]] = state.counts.get(r[side], 0.) + weight
    x, y, w = np.asarray(design), np.asarray(response), np.asarray(weights)
    def objective(theta):
        eta = x @ theta
        delta = theta - theta0
        mu = np.exp(eta)
        loss = np.sum(w * (mu - y * eta)) + delta @ precision @ delta / 2
        grad = x.T @ (w * (mu - y)) + precision @ delta
        return float(loss), grad
    bounds = [(None, None)] * 2 + [(-config["parameter_bound"], config["parameter_bound"])] * (4 * n)
    fitted = minimize(objective, theta0, jac=True, method="L-BFGS-B", bounds=bounds, options={"maxiter": config["max_iterations"]})
    if not fitted.success:
        raise RuntimeError("Strength MAP fit did not converge")
    state.theta = fitted.x
    mu = np.exp(x @ fitted.x)
    state.covariance = np.linalg.inv(x.T @ ((w * mu)[:, None] * x) + precision)
    hg, ag = np.asarray(actual)[::2], np.asarray(actual)[1::2]
    lh, la = mu[::2], mu[1::2]
    def rho_loss(rho):
        tau = np.ones(len(hg))
        tau[(hg == 0) & (ag == 0)] = (1 - lh * la * rho)[(hg == 0) & (ag == 0)]
        tau[(hg == 0) & (ag == 1)] = (1 + lh * rho)[(hg == 0) & (ag == 1)]
        tau[(hg == 1) & (ag == 0)] = (1 + la * rho)[(hg == 1) & (ag == 0)]
        tau[(hg == 1) & (ag == 1)] = 1 - rho
        if np.any(tau <= 0):
            return np.inf
        return float(-np.sum(w[::2] * np.log(tau)) + config["rho_prior_precision"] * rho ** 2 / 2)
    rho = minimize_scalar(rho_loss, bounds=(-config["rho_bound"], config["rho_bound"]), method="bounded")
    if not rho.success:
        raise RuntimeError("Dixon–Coles dependence fit did not converge")
    state.rho = float(rho.x)
    return state
