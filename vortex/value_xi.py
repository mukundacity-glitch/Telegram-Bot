"""One-deadline legal FPL XI, combining verified forecasts and the transfer market."""
from collections import Counter
from math import isfinite
from os import getenv

from requests import RequestException

from .autonomous_content import Plan
from .editorial_inputs import RequiredInput, player_feed_configured, verified_player_feed
from .fpl import upcoming_deadline
from .publication_rules import fetch_verified_xpts
from .wildcard import QUOTAS, POSITION_LABEL, BUDGET, solve, number

MODEL_LABEL = "MODEL xPTS"
OFFICIAL_LABEL = "FPL PROJECTED PTS"
BUY_WEIGHT = .75


def fixtures_for(snapshot, team, gw):
    rows = []
    for f in snapshot.fixtures:
        if f.get("event") != gw or f.get("finished") or not f.get("kickoff_time"):
            continue
        if team not in (f.get("team_h"), f.get("team_a")):
            continue
        home = team == f.get("team_h")
        opp = snapshot.teams.get(f.get("team_a" if home else "team_h"), {}).get("short_name")
        fdr = f.get("team_h_difficulty" if home else "team_a_difficulty")
        if not opp or type(fdr) is not int or not 1 <= fdr <= 5 or type(f.get("id")) is not int:
            raise RequiredInput("Incomplete official fixture data for Value Board")
        rows.append({"id": f["id"], "opponent": opp, "side": "H" if home else "A", "fdr": fdr})
    return sorted(rows, key=lambda r: r["id"])


def market_ranks(players):
    ranks = {}
    for pos in QUOTAS:
        rows = sorted((p for p in players if p.get("element_type") == pos
                       and type(p.get("transfers_in_event")) is int and p["transfers_in_event"] >= 0),
                      key=lambda p: (-p["transfers_in_event"], p["id"]))
        last, rank = None, 0
        for i,p in enumerate(rows):
            if p["transfers_in_event"] != last:
                rank = i+1
                last = p["transfers_in_event"]
            ranks[p["id"]] = (rank, len(rows))
    return ranks


def projection_rows(feed, player_id, gw, matches):
    rows = (feed.get("players") or {}).get(str(player_id), {}).get("fixtures") or []
    exact = [r for r in rows if r.get("gw") == gw]
    expected = {r["id"] for r in matches}
    if len(exact) != len(expected) or {r.get("fixture_id") for r in exact} != expected:
        return None
    if any(type(r.get("xpts")) not in (float, int) or not isfinite(r["xpts"])
           or not 0 <= r["xpts"] <= 40 for r in exact):
        return None
    return sum(r["xpts"] for r in exact)


def build(slot, snapshot, now, evidence, *, model=None):
    gw, deadline = snapshot.gameweek(), upcoming_deadline(snapshot)
    if not gw or not deadline or now >= deadline:
        raise RequiredInput("No open official gameweek deadline")
    official_next = [e["id"] for e in snapshot.events if e.get("is_next") is True] == [gw]
    # Use the same verified editorial forecast when configured. Never force a
    # five-week model computation after Press when official GW projections exist.
    feed, independent = {}, {}
    if model is not None or player_feed_configured():
        try:
            feed = verified_player_feed(snapshot, now, evidence.session, payload=model)
        except (RequiredInput, ValueError, RequestException):
            pass
    if not feed.get("players"):
        try:
            independent = fetch_verified_xpts(now, snapshot, evidence.session)
        except (ValueError, RequestException):
            pass
    played = Counter(club for f in snapshot.fixtures if f.get("finished")
                     for club in (f.get("team_h"), f.get("team_a")))
    market = market_ranks(snapshot.players)
    matches = {t: fixtures_for(snapshot, t, gw) for t in snapshot.teams}
    options = []
    for p in snapshot.players:
        pid, club, pos = (p.get(k) for k in ("id", "team", "element_type"))
        if (pid not in market or pos not in QUOTAS or not matches.get(club) or not played[club]
                or p.get("status") != "a" or p.get("chance_of_playing_next_round") not in (None,100)
                or not snapshot.photo_code(p) or type(p.get("now_cost")) is not int or p["now_cost"] <= 0
                or number(p.get("starts")) / played[club] < (.6 if pos==1 else .42)
                or number(p.get("minutes")) / played[club] < (54 if pos==1 else 38)):
            continue
        f = matches[club]
        m = projection_rows(feed,pid,gw,f)
        if m is None and independent:
            joined = [independent.get((pid,r["id"]), {}) for r in f]
            if all(r.get("gw") == gw and type(r.get("xpts")) in (int,float)
                   and isfinite(r["xpts"]) and 0 <= r["xpts"] <= 40 for r in joined):
                m = sum(r["xpts"] for r in joined)
        ep = number(p.get("ep_next"), -1)
        rank,pop = market[pid]
        bonus = BUY_WEIGHT * max(0., 1-(rank-1)/max(1,pop*.35))
        options.append((p, f,m,ep if official_next and 0 < ep <= 40 else None,rank,pop,bonus))
    # All selected players come from one projection method. Where the trusted
    # source cannot produce a legal XI, official ep_next stays separately labeled.
    projections = [(2, MODEL_LABEL),(3, OFFICIAL_LABEL)]
    for col, method in projections:
        pool = [row for row in options if row[col] is not None]
        count = Counter(r[0]["element_type"] for r in pool)
        if any(count[pos] < n for pos,n in QUOTAS.items()):
            continue
        # Start at least one of the most-bought high-forecast players in
        # each position whenever legal. A low-forecast bandwagon cannot qualify.
        floors = {pos: max(r[col] for r in pool if r[0]["element_type"] == pos)-2.0 for pos in QUOTAS}
        groups = [tuple(sorted(
            (i for i,row in enumerate(pool) if row[0]["element_type"]==pos and row[col]>=floors[pos]),
            key=lambda i:(pool[i][4],-pool[i][col],pool[i][0]["id"]))[:8]) for pos in QUOTAS]
        try:
            squad_idx, starts, _ = solve([r[0] for r in pool],
                                        [[row[col]+row[6]] for row in pool], time_limit=7, first_week_weight=1,
                                        required_starter_groups=groups)
        except RequiredInput:
            try:
                squad_idx, starts, _ = solve([r[0] for r in pool],
                                            [[row[col]+row[6]] for row in pool], time_limit=7, first_week_weight=1)
            except RequiredInput:
                continue
        break
    else:
        raise RequiredInput("No legal £100m squad with comparable next-gameweek projections and verified availability")
    projected=lambda i: (pool[i][col],pool[i][0]["transfers_in_event"],-pool[i][0]["id"])
    xi=sorted(starts[0], key=lambda i:(pool[i][0]["element_type"], -projected(i)[0], pool[i][0]["id"]))
    c,vc=sorted(xi,key=projected,reverse=True)[:2]
    bench=sorted(set(squad_idx)-set(xi), key=lambda i:(pool[i][0]["element_type"]!=1,-projected(i)[0],pool[i][0]["id"]))
    players=[pool[i][0] for i in xi+bench]
    ids=lambda a: [pool[i][0]["id"] for i in a]
    values={str(pool[i][0]["id"]): {"points":round(pool[i][col],2), "fixtures":pool[i][1],
                 "buy_rank":pool[i][4], "position_population":pool[i][5],
                 "bought":pool[i][0]["transfers_in_event"]} for i in xi+bench}
    formation="-".join(str(sum(pool[i][0]["element_type"]==p for i in xi)) for p in (2,3,4))
    cost=sum(p["now_cost"] for p in players)
    total=round(sum(pool[i][col] for i in xi+[c]),2)
    trends={}
    for pos in QUOTAS:
        i=max((i for i in xi if pool[i][0]["element_type"]==pos),
              key=lambda i:(pool[i][0]["transfers_in_event"], *projected(i)))
        trends[str(pos)]=pool[i][0]["id"]
    sources=[]
    if method==MODEL_LABEL:
        if feed.get("players") and feed.get("methodology_url") and not feed.get("private_edition"):
            sources.append(feed["methodology_url"])
        elif independent and getenv("FPL_XPTS_SNAPSHOT_URL"):
            sources.append(getenv("FPL_XPTS_SNAPSHOT_URL"))
    title=f"GW{gw} VALUE BOARD • RECOMMENDED XI"
    caption="\n".join((title,
        f"{formation} | £{cost/10:.1f}m squad | {total:.2f} {method.lower()} incl. captain.",
        f"Captain: {snapshot.name(pool[c][0])} | Vice: {snapshot.name(pool[vc][0])}.",
        "One gameweek only. High projections plus transfers in by position. General squad, not personal account moves.",
        f"#FPL #FPLVortex #FPLTransfers #GW{gw}"))
    return Plan(slot.task,slot.edition,title,caption,gw,players,[],"value_xi",
                {"xi":ids(xi), "bench":ids(bench), "captain":ids([c])[0], "vice":ids([vc])[0],
                 "formation":formation, "cost":cost, "total":total, "method":method,
                 "buys_weight":BUY_WEIGHT,"values":values,"trends":trends,"sources":sources,
                 "data_at":snapshot.fetched_at.isoformat(),"deadline":deadline.isoformat()})
