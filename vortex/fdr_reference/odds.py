"""Fresh bookmaker probabilities, power de-vig and constrained score-rate fitting."""
from __future__ import annotations

import os
from datetime import datetime

import numpy as np
from scipy.optimize import brentq, minimize

from .probabilities import score_matrix, summary


def devig(decimal_odds: list[float]) -> np.ndarray:
    """Power method: choose k such that sum((1/odds)**k) == 1."""
    values = np.asarray(decimal_odds, dtype=float)
    if not np.isfinite(values).all() or np.any(values <= 1) or len(values) < 2:
        raise ValueError("Invalid decimal market prices")
    q = 1 / values
    k = brentq(lambda power: np.sum(q ** power) - 1, 0.001, 100.)
    return q ** k


def collect(client, boot: dict, fixtures: list[dict], now: datetime, config: dict, normalise) -> tuple[dict, str]:
    """Join exact clubs and kickoff; reject stale, incomplete or unmatched markets."""
    key = os.getenv("ODDS_API_KEY") or os.getenv("THE_ODDS_API_KEY", "")
    if not key:
        return {}, "ODDS_API_KEY unavailable; model-only forecasts"
    def validate(payload):
        if not isinstance(payload, list):
            raise ValueError("Invalid odds payload")
        for row in payload:
            if not all(k in row for k in ("home_team", "away_team", "commence_time", "bookmakers")):
                raise ValueError("Incomplete odds event")
    feed = client.feed("market_odds", config["url"], "odds", validate, params={"apiKey": key, "regions": config["regions"], "markets": config["markets"], "oddsFormat": "decimal"}, allow_stale=False)
    names = {normalise(t["name"]): int(t["id"]) for t in boot["teams"]}
    games = {}
    for event in feed.data:
        home, away = names.get(normalise(event["home_team"])), names.get(normalise(event["away_team"]))
        if home is None or away is None:
            continue
        kickoff = datetime.fromisoformat(event["commence_time"].replace("Z", "+00:00"))
        hits = [f for f in fixtures if f["team_h"] == home and f["team_a"] == away and f.get("kickoff_time") and not f.get("started") and abs((datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00")) - kickoff).total_seconds()) <= config["kickoff_tolerance_seconds"]]
        if len(hits) != 1 or kickoff <= now:
            continue
        books = []
        for book in event["bookmakers"]:
            markets = {m["key"]: m for m in book.get("markets", [])}
            if not all(k in markets for k in ("h2h", "totals")):
                continue
            try:
                timestamps = [datetime.fromisoformat((markets[k].get("last_update") or book["last_update"]).replace("Z", "+00:00")) for k in ("h2h", "totals")]
                if any(not 0 <= (now - stamp).total_seconds() <= config["max_age_seconds"] for stamp in timestamps):
                    continue
                outcomes = {normalise(r["name"]): r["price"] for r in markets["h2h"]["outcomes"]}
                fair = devig([outcomes[normalise(event["home_team"])], outcomes[normalise("Draw")], outcomes[normalise(event["away_team"])]])
                totals = {r["name"].lower(): r["price"] for r in markets["totals"]["outcomes"] if r.get("point") == config["total_line"]}
                over = devig([totals["over"], totals["under"]])[0]
                books.append((fair.tolist() + [float(over)], min(timestamps).isoformat()))
            except (KeyError, ValueError, TypeError):
                continue
        if books:
            probabilities = np.median([r[0] for r in books], axis=0)
            probabilities[:3] /= probabilities[:3].sum()
            games[int(hits[0]["id"])] = {"probabilities": probabilities.tolist(), "books": len(books), "as_of_utc": min(r[1] for r in books)}
    return games, f"Fresh complete markets matched to {len(games)} fixtures"


def fit_rates(market: dict, prior: np.ndarray, probability_config: dict, config: dict) -> tuple[np.ndarray | None, float]:
    """A 1X2 + totals fit supplies rates, with a small regularizer for identifiability."""
    target = np.asarray(market["probabilities"])
    def objective(log_rates):
        rates = np.exp(log_rates)
        matrix = score_matrix(*rates, 0., probability_config)
        s = summary(matrix)
        x, y = np.indices(matrix.shape)
        predicted = np.array([s["home_win"], s["draw"], s["away_win"], matrix[(x + y) > config["total_line"]].sum()])
        return float(np.sum((predicted - target) ** 2) + config["fit_prior_precision"] * np.sum((log_rates - np.log(prior)) ** 2))
    result = minimize(objective, np.log(prior), method="L-BFGS-B", bounds=[(np.log(config["min_rate"]), np.log(config["max_rate"]))] * 2)
    return (np.exp(result.x) if result.success and result.fun <= config["max_fit_loss"] else None), float(result.fun)


def weight(effective_matches: float, config: dict) -> float:
    """Unvalidated conservative default; must be tuned only when historical odds exist."""
    return config["max_weight"] * config["prior_matches"] / (config["prior_matches"] + max(0., effective_matches))
