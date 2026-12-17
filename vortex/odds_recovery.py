"""Keyless public fixture odds, then explicit historical FPL model estimates.
No synthetic bookmaker quotes. Public quotes must match the official fixture and
have a verifiable recent publication timestamp; otherwise use finished scores.
"""
import csv
import io
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import exp, isfinite
from zoneinfo import ZoneInfo

import requests

from .market_odds import canonical, _datetime
from .odds_model import model_from_consensus, predicted_probabilities, most_likely_score

URL = "https://www.football-data.co.uk/fixtures.csv"
FPL_URL = "https://fantasy.premierleague.com/api/fixtures/"
BOOKS = ("B365", "PS", "WH", "BW", "IW", "VC", "BF", "BFD", "BMGM")
UK = ZoneInfo("Europe/London")


def rates_model(home, away, source, mark):
    h, d, a, _ = predicted_probabilities(home, away)
    return {**most_likely_score(home, away), "home_goals": round(home, 2),
            "away_goals": round(away, 2), "home_cs": round(100*exp(-away)),
            "away_cs": round(100*exp(-home)), "home_win_model_pct": round(100*h, 1),
            "draw_model_pct": round(100*d, 1), "away_win_model_pct": round(100*a, 1),
            "source": source, "forecast_source": mark}


def _prob(row, keys):
    try:
        prices = [float(row.get(k, "")) for k in keys]
        if not all(isfinite(v) and 1.01 < v <= 80 for v in prices):
            return None
        inverse = [1/v for v in prices]
        total = sum(inverse)
        if 0.99 <= total <= 1.4:
            return [v/total for v in inverse]
    except (TypeError, ValueError):
        pass
    return None


def public_quotes(snapshot, fixtures, session=None):
    now = snapshot.fetched_at
    try:
        response = (session or requests).get(URL, timeout=8,
            headers={"Accept": "text/csv", "User-Agent": "FPLVortex/1.0"})
        response.raise_for_status()
        stamp = parsedate_to_datetime(response.headers.get("Last-Modified", ""))
        if stamp.tzinfo is None or not timedelta(0) <= now-stamp <= timedelta(days=5):
            return {}
        if len(response.text) > 2_000_000:
            return {}
        data = list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff"))))
    except (requests.RequestException, ValueError, TypeError, AttributeError, OverflowError):
        return {}
    result = {}
    for f in fixtures:
        kick = _datetime(f.get("kickoff_time"))
        if kick is None or kick <= now or f.get("started") or f.get("finished"):
            continue
        home = canonical(snapshot.teams.get(f.get("team_h"), {}).get("name", ""))
        away = canonical(snapshot.teams.get(f.get("team_a"), {}).get("name", ""))
        matches = []
        for row in data:
            if row.get("Div") != "E0" or canonical(row.get("HomeTeam","")) != home or canonical(row.get("AwayTeam","")) != away:
                continue
            try:
                at = datetime.strptime(row["Date"]+" "+row["Time"], "%d/%m/%Y %H:%M").replace(tzinfo=UK)
            except (KeyError, ValueError, TypeError):
                continue
            if abs(at-kick) <= timedelta(minutes=90):
                matches.append(row)
        if len(matches) != 1:
            continue
        row = matches[0]
        hda = [p for k in BOOKS if (p := _prob(row, [k+"H",k+"D",k+"A"]))]
        totals = [p for k in BOOKS if (p := _prob(row, [k+">2.5",k+"<2.5"]))]
        if len(hda) < 2:
            continue
        probs = [sum(p[i] for p in hda)/len(hda) for i in range(3)]
        partial = dict(home_win_market_pct=round(100*probs[0],1),
                       draw_market_pct=round(100*probs[1],1), away_win_market_pct=round(100*probs[2],1),
                       forecast_source="W", source="Football-Data.co.uk published odds snapshot",
                       quote_at=stamp.isoformat())
        if len(totals) >= 2:
            model = model_from_consensus(dict(home=probs[0],draw=probs[1],away=probs[2],
                over25=sum(p[0] for p in totals)/len(totals),books_h2h=len(hda),
                books_totals=len(totals),updated_at=stamp.isoformat()))
            if model:
                partial = {**model, **partial}
        result[f["id"]] = partial
    return result


def history_model(snapshot, fixtures):
    """Shrink venue-specific team scoring/conceding rates toward league means."""
    now = snapshot.fetched_at
    history = []
    for row in snapshot.fixtures:
        kick = _datetime(row.get("kickoff_time"))
        h, a = row.get("team_h_score"), row.get("team_a_score")
        if (row.get("finished") is True and kick and kick < now and
                type(h) is int and type(a) is int and 0 <= h <= 15 and 0 <= a <= 15):
            history.append(row)
    if len(history) < 20:
        return {}
    hg = sum(r["team_h_score"] for r in history)/len(history)
    ag = sum(r["team_a_score"] for r in history)/len(history)
    if min(hg, ag) <= 0:
        return {}
    def rate(rows, key, prior):
        return (sum(r[key] for r in rows)+5*prior)/(len(rows)+5)
    output = {}
    for f in fixtures:
        if f.get("started") or f.get("finished"):
            continue
        kick = _datetime(f.get("kickoff_time"))
        if kick is None or kick <= now:
            continue
        h = [r for r in history if r.get("team_h")==f.get("team_h")]
        a = [r for r in history if r.get("team_a")==f.get("team_a")]
        if not h or not a:
            continue
        lh = min(5.5,max(.05,rate(h,"team_h_score",hg)*rate(a,"team_h_score",hg)/hg))
        la = min(5.5,max(.05,rate(a,"team_a_score",ag)*rate(h,"team_a_score",ag)/ag))
        output[f["id"]] = rates_model(lh,la,"Official FPL completed-results Poisson estimate","F")
    return output


def recover(snapshot, fixtures, session=None):
    from .odds_board import complete
    web = public_quotes(snapshot, fixtures, session)
    missing = [f for f in fixtures if not complete(web.get(f["id"], {}))]
    history = history_model(snapshot, missing)
    for f in missing:
        fid = f["id"]
        if fid in history:
            # Market win odds remain identifiable independently of historical goal rates.
            web[fid] = {**web.get(fid, {}), **history[fid]}
            if web[fid].get("home_win_market_pct") is not None:
                web[fid]["win_source"] = "W"
    return web
