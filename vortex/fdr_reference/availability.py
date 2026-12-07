"""Graded availability and replacement-adjusted player importance proxies."""
from __future__ import annotations

import math

import numpy as np


def estimate(boot: dict, summaries: dict[int, dict], config: dict) -> dict[int, dict]:
    """Use season minutes/xGI plus recent element-summary minutes for flagged players."""
    players = boot["elements"]
    pooled = {}
    for position in {p["element_type"] for p in players}:
        peers = [p for p in players if p["element_type"] == position]
        minutes = sum(float(p.get("minutes") or 0) for p in peers)
        xgi = sum(float(p.get("expected_goals") or 0) + float(p.get("expected_assists") or 0) for p in peers)
        pooled[position] = xgi / minutes if minutes else 0.
    teams = {}
    for team in boot["teams"]:
        squad = [p for p in players if p["team"] == team["id"]]
        contributions = []
        for p in squad:
            minutes = float(p.get("minutes") or 0)
            rate = (float(p.get("expected_goals") or 0) + float(p.get("expected_assists") or 0) + pooled[p["element_type"]] * config["position_prior_minutes"]) / (minutes + config["position_prior_minutes"])
            recent = summaries.get(p["id"], {}).get("history", [])[-config["recent_games"]:]
            minute_weight = float(np.mean([r["minutes"] for r in recent])) if recent else minutes / max(1, sum(1 for e in boot["events"] if e.get("finished")))
            # Shares are importance proxies, not independently estimated causal player effects.
            attack = rate * max(minutes, minute_weight * config["recent_games"])
            defence = max(minutes, minute_weight * config["recent_games"]) * config["defensive_position_weights"][str(p["element_type"])]
            chance = p.get("chance_of_playing_next_round")
            q = config["unknown_chance"].get(p.get("status", "a"), 1.) if chance is None else float(chance) / 100
            if not math.isfinite(q) or not 0 <= q <= 1:
                raise ValueError("Invalid official player availability")
            contributions.append((p, attack, defence, q))
        attack_total, defence_total = sum(r[1] for r in contributions), sum(r[2] for r in contributions)
        attack_loss = sum((1 - r[3]) * r[1] / attack_total for r in contributions) if attack_total else 0.
        defence_loss = sum((1 - r[3]) * r[2] / defence_total for r in contributions) if defence_total else 0.
        retained = 1 - config["replacement_fraction"]
        teams[int(team["id"])] = {"attack_multiplier": 1 - min(config["max_attack_loss"], attack_loss * retained),
                                   "defence_multiplier": 1 + min(config["max_defence_weakening"], defence_loss * retained),
                                   "flagged_players": [{"id": r[0]["id"], "name": r[0]["web_name"], "availability": r[3], "news": r[0].get("news", ""), "news_added": r[0].get("news_added"), "history_available": r[0]["id"] in summaries} for r in contributions if r[3] < 1],
                                   "method": "minutes and position-shrunk xGI importance; unvalidated replacement effect"}
    return teams
