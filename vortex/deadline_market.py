"""Two market-backed forecast editions keyed to the official FPL deadline."""
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from .autonomous_schedule import publication_key, season_id
from .deadline_priority import LEAD as VALUE_LEAD, VALUE_BOARD
from .fpl import upcoming_deadline
from .publishing_window import allowed, before_cutoff
from .syndication import NewsPost, load_journal, publish_shared, save_journal
from .telegram_spacing import DeliveryDeferred, GAP, blocked_until

ET=ZoneInfo("America/New_York")
LEAD=timedelta(hours=1)
EARLY_DELAY=timedelta(hours=4)
RETRY=timedelta(minutes=30)
from .graphic_numbers import updated_label
EDITION=updated_label("deadline-market-forecast")


def when(value):
    if not isinstance(value,str):
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt if dt.tzinfo else None
    except ValueError:
        return None


def early_target(ended, *, fixture_live=False):
    local=(ended+EARLY_DELAY).astimezone(ET)
    if fixture_live:
        from .fixture_schedule import OPEN, CLOSE
        if local.time() > CLOSE:
            local += timedelta(days=1)
            return local.replace(hour=7,minute=0,second=0,microsecond=0)
        if local.time() < OPEN:
            return local.replace(hour=7,minute=0,second=0,microsecond=0)
        return local
    if local.hour>=22:
        return (local+timedelta(days=1)).replace(hour=6,minute=0,second=0,microsecond=0)
    if local.hour<6:
        return local.replace(hour=6,minute=0,second=0,microsecond=0)
    return local


def observe_close(snapshot, gw, now, state):
    """Timestamp a complete round from FPL's finished flags, not from kickoff."""
    if gw<=1:
        return None
    record=state.get("close:"+str(gw-1),{})
    at=when(record.get("confirmed"))
    if at:
        return at
    fixtures=[f for f in snapshot.fixtures if f.get("event")==gw-1]
    times=[when(f.get("kickoff_time")) for f in fixtures]
    if not fixtures or any(f.get("finished") is not True for f in fixtures) or not all(times):
        return None
    last=max(times)
    if not timedelta(hours=1,minutes=40)<=now-last<=timedelta(hours=30):
        return None  # No pretending a long-finished round just ended.
    state["close:"+str(gw-1)]={"confirmed":now.isoformat()}
    return now


def opportunities(snapshot, now, state, value):
    deadline=upcoming_deadline(snapshot)
    gw=snapshot.gameweek()
    if not deadline or now>=deadline-LEAD:
        return []
    cutoff=deadline-LEAD
    from .fixture_dispatch import live_enabled
    fixture_live=live_enabled(now)
    if fixture_live:
        from .fixture_schedule import OPEN
        local_cutoff=cutoff.astimezone(ET)
        if local_cutoff.time()<=OPEN:
            target=(local_cutoff-timedelta(days=1)).replace(hour=19,minute=0,second=0,microsecond=0)
            if now>=target:
                return [("final",target,cutoff)]
    ended=observe_close(snapshot,gw,now,state)
    results=[]
    value_done=when(value.get("confirmed_at"))
    if value_done and value_done<=now:
        return [("final",value_done+GAP,cutoff)]
    # Without a Value receipt, allow independently sourced Final Odds once
    # Value's reserved window has closed. Shared spacing still applies.
    if now>=deadline-VALUE_LEAD:
        last=when(value.get("last_platform_at"))
        due=max(deadline-VALUE_LEAD,last+GAP) if last else deadline-VALUE_LEAD
        return [("final",due,cutoff)]
    if ended:
        target=early_target(ended,fixture_live=fixture_live)
        if target<cutoff:
            results.append(("early",target,min(cutoff,target+timedelta(hours=18))))
    return results


def forecast(snapshot):
    """Use the existing bookmaker pipeline first; fall back to labeled Solio rates."""
    from .market_odds import verified_match_odds
    from .odds_board import complete
    from .odds_model import most_likely_score
    from .solio import solio_match_projections
    gw=snapshot.gameweek()
    fixtures=[f for f in snapshot.fixtures if f.get("event")==gw
              and f.get("finished") is not True and f.get("started") is not True]
    if not fixtures or len(fixtures)>12 or len({f.get("id") for f in fixtures})!=len(fixtures):
        raise ValueError("The market board needs unique verified fixture IDs")
    odds=verified_match_odds(snapshot,fixtures)
    missing=[f for f in fixtures if not complete(odds.get(f["id"],{}))]
    if missing:
        fallback=solio_match_projections(snapshot,missing)
        for f in missing:
            rates=fallback.get(f["id"],{})
            if complete(rates):
                odds[f["id"]]={**rates,**most_likely_score(rates["home_goals"],rates["away_goals"]),
                               "forecast_source":"S"}
    from .odds_recovery import recover
    missing = [f for f in fixtures if not complete(odds.get(f["id"], {}))]
    if missing:
        for fid, rates in recover(snapshot, missing).items():
            if complete(rates):
                odds[fid] = rates
    return table(snapshot,fixtures,odds)


def table(snapshot,fixtures,quotes):
    rows=[]
    covered=0
    for f in fixtures:
        odds=quotes.get(f["id"],{})
        home=snapshot.teams[f["team_h"]]
        away=snapshot.teams[f["team_a"]]
        score=odds.get("model_score")
        good=(isinstance(score,(list,tuple)) and len(score)==2
              and all(type(x) is int and 0<=x<=12 for x in score)
              and all(type(odds.get(k)) in (int,float) and 0<=odds[k]<=bound for k,bound in
                      (("home_goals",12),("away_goals",12),("home_cs",100),("away_cs",100),
                       ("model_score_pct",100))))
        covered+=good
        for side,team,opp,venue in (("home",home,away,"H"),("away",away,home,"A")):
            rows.append({"team":team["short_name"],"tc":team["code"],"opp":opp["short_name"],
                         "oc":opp["code"],"venue":venue,
                         "source":odds.get("forecast_source","M") if good else None,
                         "cs":odds[side+"_cs"] if good else None,
                         "goals":odds[side+"_goals"] if good else None,
                         "score":f"{score[0]}–{score[1]}" if good and venue=="H" else
                                 f"{score[1]}–{score[0]}" if good else "—",
                         "prob":odds["model_score_pct"] if good else None})
    rows.sort(key=lambda r:(r["cs"] is None,-(r["cs"] or 0),r["team"],r["opp"]))
    return rows,covered,len(fixtures)


from .fixture_dispatch import live_enabled as live_enabled_for_market


def fixture_hours(now):
    from .fixture_schedule import OPEN, CLOSE
    return OPEN <= now.astimezone(ET).time() <= CLOSE


def tick(snapshot,now,root,editorial,telegram_factory,discord_factory,*,clock):
    """Called after protected Press/Value/Price and before the regular queue."""
    dir=Path(root)
    season=season_id(snapshot,now)
    gw=snapshot.gameweek()
    state_path=dir/"state"/f"deadline_market_{season}.json"
    receipts_path=dir/"state"/"deadline_market_receipts.json"
    state=load_journal(state_path)
    old_state=dict(state)
    value=dict(editorial.get(publication_key(VALUE_BOARD,now,gw,season),{}))
    # The regular edition's "at" is generation time, not acceptance time.
    # Press is optional; confirmed Value waits 45 minutes from the last
    # actual platform send. No receipt by the Value stop never blocks Odds.
    if value.get("identity") and type(value.get("pages")) is int and value["pages"]>0:
        delivered=load_journal(dir/"state"/"chatgpt_deliveries.json")
        checks=[delivered.get(f'{value["identity"]}:page{i+1}',{}) for i in range(value["pages"])]
        stamps=[]
        for i,receipt in enumerate(checks):
            for flag,field in (("delivered","telegram_delivered_at"),
                               ("discord_delivered","discord_delivered_at")):
                if receipt.get(flag):
                    seen=state.setdefault(f"value-receipt:GW{gw}:{i}:{flag}",{"at":now.isoformat()})
                    stamps.append(when(receipt.get(field)) or when(seen["at"]))
        if stamps:
            value["last_platform_at"]=max(stamps).isoformat()
        if len(stamps)==2*len(checks):
            value["confirmed_at"]=value["last_platform_at"]
    slots=opportunities(snapshot,now,state,value)
    if old_state!=state:
        save_journal(state_path,state)
    receipts=load_journal(receipts_path)
    for phase,due,cut in slots:
        ident=f"market-vortex:{season}:GW{gw}:{phase}"
        prior=receipts.get(ident,{})
        if ((prior.get("delivered") and prior.get("discord_delivered"))
                or prior.get("telegram_send_pending") or prior.get("discord_send_pending")):
            continue
        live=clock()
        if live_enabled_for_market(live) and not fixture_hours(live):
            continue
        if not due<=live<cut or not allowed(live) or blocked_until(live):
            continue
        item=state.get(ident,{})
        attempted=when(item.get("attempted"))
        if attempted and live-attempted<RETRY:
            continue
        # Rebuild expired market art only before any platform receipt exists.
        if item.get("caption") and not prior:
            prepared=when(item.get("prepared"))
            asset=dir/"outbox"/"assets"/item.get("asset","")
            if (not prepared or live-prepared>timedelta(hours=2) or
                    not asset.is_file() or sha256(asset.read_bytes()).hexdigest()!=item.get("digest")):
                item={}
        try:
            with before_cutoff(cut):
                if not item.get("caption"):
                    rows,covered,total=forecast(snapshot)
                    if clock()>=cut:
                        return None
                    name="Final Market Odds" if phase=="final" else "Early Market Odds"
                    lead=rows[0]
                    solio=sum(r["source"]=="S" for r in rows)//2
                    counts = {k: sum(r["source"] == k for r in rows)//2 for k in ("M","S","W","F")}
                    summary = (f"{lead['team']} leads for modeled clean sheets ({lead['cs']:.0f}%). " if covered else "Forecast sources unavailable; official fixtures shown. ")
                    text=(f"{EDITION} • GW{gw} {name}\n" + summary +
                          f"{counts['M']} market, {counts['S']} Solio, {counts['W']} web, {counts['F']} FPL model ({covered}/{total}). "
                          "Exact scores are model probabilities, not quoted prices.\n"
                          "#FPL #PremierLeague #FPLVortex")
                    from .deadline_market_graphic import render
                    asset=dir/"outbox"/"assets"/("vortex-"+sha256(ident.encode()).hexdigest()[:18]+".png")
                    render(rows,gw,name,asset,live)
                    item={"caption":text,"asset":asset.name,"digest":sha256(asset.read_bytes()).hexdigest(),
                          "name":name,"prepared":live.isoformat()}
                item["attempted"]=live.isoformat()
                state[ident]=item
                save_journal(state_path,state)
                asset=dir/"outbox"/"assets"/item["asset"]
                prepared=when(item.get("prepared"))
                if (not asset.is_file() or sha256(asset.read_bytes()).hexdigest()!=item["digest"]
                        or not prepared or clock()-prepared>timedelta(hours=2) or clock()>=cut):
                    raise ValueError("Frozen market board missing, stale or outside its deadline")
                post=NewsPost(ident,item["name"],item["caption"],gw,asset,"The Odds API / Solio Analytics / Football-Data.co.uk / Official FPL",
                              telegram_document=True)
                done=publish_shared(post,receipts_path,telegram_factory(),discord_factory(),now_iso=clock().isoformat())
                now=clock()
                return {"status":"vortex-market-"+phase,"at":now.isoformat(),"eastern_at":now.astimezone(ET).isoformat(),
                        "queue_enumerated":False,"new_posts":int(done.get("delivered",False)),
                        "next_due":{"post":"regular-queue","trigger":(now+GAP).isoformat()}}
        except (RuntimeError,ValueError,OSError,DeliveryDeferred) as exc:
            item["attempted"]=live.isoformat()
            state[ident]=item
            save_journal(state_path,state)
            print("Market forecast held: "+type(exc).__name__)
    return None
