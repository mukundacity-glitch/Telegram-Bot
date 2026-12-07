"""Both official season-to-date 'against' tables, from fixture-level FPL points."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .autonomous_content import retrying_session
from .graphic_numbers import updated_label

NUMBER = updated_label("fri-season-against")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .fpl import _fetch_json, latest_completed_gw
from .wed_most_sold import _asset, _font


TITLE = "FPL Season-to-Date: Against Each Club"


def _official(path):
    with retrying_session() as session:
        return _fetch_json(session,path)


def _fixture_sides(fixture):
    side={}
    for stat in fixture["stats"]:
        for key in ("h","a"):
            for item in stat[key]:
                pid=item["element"]
                if pid in side and side[pid]!=key:
                    raise ValueError("Conflicting official club assignment within the same fixture")
                side[pid]=key
    return side


def _unscored(stats):
    return all(x["points"]==0 and (x["identifier"]!="minutes" or not x.get("value")) for x in stats)


def compute(snapshot,through,rounds,load_history):
    fixtures={f["id"]:f for f in snapshot.fixtures if f.get("event") in range(1,through+1) and f.get("finished") is True}
    if not fixtures or set(rounds)!={f["event"] for f in fixtures.values()}:
        raise ValueError("Official season scoring coverage incomplete")
    sides={fid:_fixture_sides(f) for fid,f in fixtures.items()}
    scores={i:dict(dc=0,points=0,played=0,form=[]) for i in snapshot.teams}
    per_game=defaultdict(list)
    all_histories={}
    # Most membership appears in the official fixture event statistics. Pull
    # historical element detail only for those omitted, never use current club.
    missing={}
    accounted=set()
    for gw,payload in sorted(rounds.items()):
        elements=payload.get("elements")
        if not elements or len({p["id"] for p in elements})!=len(elements):
            raise ValueError("Invalid official live scoring records")
        verify_total=all(f.get("finished") is True for f in snapshot.fixtures if f.get("event")==gw)
        for el in elements:
            pid=el["id"]
            values=[]
            for exp in el.get("explain",()):
                fid,stats=exp["fixture"],exp["stats"]
                if fid not in fixtures or fixtures[fid]["event"]!=gw:
                    if verify_total and not _unscored(stats):
                        raise ValueError("Unreconciled official fixture points")
                    continue
                if (pid,fid) in accounted:
                    raise ValueError("Duplicate official player/fixture scoring")
                accounted.add((pid,fid))
                if any(type(s["points"]) is not int for s in stats):
                    raise ValueError("Official match points missing")
                points=sum(s["points"] for s in stats)
                values.append(points)
                if _unscored(stats):
                    continue
                award=sum(s["points"] for s in stats if s["identifier"]=="defensive_contribution")
                player_side=sides[fid].get(pid)
                game=(pid,points,award>0)
                if player_side:
                    per_game[(fid,player_side)].append(game)
                else:
                    missing[pid]=True
                    per_game[(fid,None)].append(game)
            total=el.get("stats",{}).get("total_points")
            if verify_total and (type(total) is not int or sum(values)!=total):
                raise ValueError("Official event totals do not match fixture point explanations")
    if missing:
        with ThreadPoolExecutor(max_workers=8) as pool:
            all_histories=dict(zip(sorted(missing),pool.map(load_history,sorted(missing))))
    for fid,fx in sorted(fixtures.items(),key=lambda kv:(kv[1].get("kickoff_time") or "",kv[0])):
        for pid,pts,dc in per_game.get((fid,None),()):
            records=[r for r in all_histories[pid].get("history",()) if r.get("fixture")==fid]
            if len(records)!=1 or type(records[0].get("was_home")) is not bool:
                raise ValueError("Historical side not verified; no partial club ranking")
            history=records[0]
            side="h" if history["was_home"] else "a"
            if history.get("opponent_team")!=fx["team_"+("a" if side=="h" else "h")]:
                raise ValueError("Historical opponent does not match the official fixture")
            per_game[(fid,side)].append((pid,pts,dc))
        for side,opp in (("h","a"),("a","h")):
            games=per_game[(fid,side)]
            if len(games)<11:
                raise ValueError("Incomplete match roster scoring; withholding all league totals")
            club=scores[fx["team_"+opp]]
            club["dc"]+=sum(k[2] for k in games)
            club["points"]+=sum(k[1] for k in games)
            club["played"]+=1
            gf,ga=fx["team_"+opp+"_score"],fx["team_"+side+"_score"]
            if type(gf) is not int or type(ga) is not int:
                raise ValueError("Official final league score missing")
            club["form"].append("W" if gf>ga else "L" if gf<ga else "D")
    return [{**r,"form":r["form"][-5:],"name":t["name"],"crest":t["code"]} for i,t in snapshot.teams.items() for r in [scores[i]]]


def build(snapshot, now):
    through=latest_completed_gw(snapshot)
    if not through or len(snapshot.teams)!=20:
        raise ValueError("Complete 20-club official season data not available")
    used=sorted({f["event"] for f in snapshot.fixtures if f.get("event") in range(1,through+1)
                 and f.get("finished") is True})
    with ThreadPoolExecutor(max_workers=10) as pool:
        rounds=dict(zip(used,pool.map(lambda gw:_official(f"event/{gw}/live/"),used)))
    rows=compute(snapshot,through,rounds,lambda pid:_official(f"element-summary/{pid}/"))
    best_dc=max(rows,key=lambda r:r["dc"])
    best_pts=max(rows,key=lambda r:r["points"])
    title="Season to Date • DC Awards and FPL Points Against"
    return {"title":title,
            "caption":f"{NUMBER} • {title}\nThrough GW{through}, opponents earned {best_dc['dc']} defensive-contribution awards against {best_dc['name']}. "
                      f"{best_pts['name']} conceded the most opponent FPL points ({best_pts['points']:,}).\n"
                      "Separate league tables from official finished-match scoring. Follow @FPLVORTEXM on X for the next update.\n#FPL #FPLVortex #FantasyPremierLeague",
            "facts":{"through":through,"rows":rows,"games":sum(r["played"] for r in rows)//2}}


def render(board,snapshot,path):
    verify_exact_master()
    facts=board["facts"];rows=facts["rows"]
    if len(rows)!=20 or len({r["crest"] for r in rows})!=20:
        raise ValueError("Both tables must include all 20 verified clubs")
    with ThreadPoolExecutor(max_workers=8) as pool:
        media=dict(pool.map(_asset,[("crest",r["crest"]) for r in rows]))
    with Image.open(MASTER) as master:
        canvas=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(canvas)
    def rect(x,y,w,h,fill,r=18):
        d.rounded_rectangle((x,y,x+w,y+h),radius=r,fill=fill)
    def txt(x,y,width,s,size,ink="#f5faff",anchor="lm"):
        s=str(s)
        while size>45 and d.textlength(s,font=_font(size))>width:
            size-=2
        d.text((x,y),s,font=_font(size),fill=ink,anchor=anchor)
    rect(1530,32,4620,495,"#0a1936",36)
    txt(3840,190,4400,"SEASON TO DATE • AGAINST EACH CLUB",190,"#f5faff","mm")
    txt(3840,407,4450,f"{NUMBER}   •   THROUGH GW{facts['through']}   •   {facts['games']} FINISHED MATCHES",
        110,"#82eaff","mm")
    for x,metric,heading,accent in (
        (115,"dc","DEFENSIVE CONTRIBUTION AWARDS AGAINST","#73eccc"),
        (3885,"points","FPL POINTS AGAINST","#ffdd79")):
        w=3680
        rect(x,570,w,175,"#103653",28)
        txt(x+60,652,w-120,heading,121,accent)
        rect(x,759,w,114,"#15304b",14)
        txt(x+55,815,260,"RANK",70,"#ace4f4")
        txt(x+570,815,1250,"CLUB",70,"#ace4f4")
        txt(x+2270,815,635,"LAST FIVE",70,"#ace4f4")
        txt(x+w-56,815,450,"TOTAL",70,"#ace4f4","rm")
        prior=None
        for i,row in enumerate(sorted(rows,key=lambda r:(-r[metric],r["name"]))):
            y=879+i*148
            if row[metric]!=prior:
                rank=i+1
                prior=row[metric]
            rect(x,y,w,137,"#182d4a" if i%2 else "#12213b")
            txt(x+58,y+68,215,f"{rank:02d}",86,accent)
            contain(canvas,media["crest",row["crest"]],(x+335,y+13,117,111),crop_alpha=True)
            txt(x+520,y+68,1620,row["name"],111)
            for j,form in enumerate(row["form"]):
                col={"W":"#72df9f","D":"#cbd7e8","L":"#fd9aae"}[form]
                txt(x+2280+j*110,y+68,105,form,88,col)
            txt(x+w-64,y+68,530,f"{row[metric]:,}",113,accent,"rm")
    rect(115,3860,7450,81,"#112843",18)
    footer="Left: opposing player-matches awarded DC points   •   Right: opposing players’ actual FPL points   •   Completed gameweeks only"
    txt(3840,3900,7300,footer,69,"#e0edfa","mm")
    approved_social_footer(canvas)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo();meta.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,format="PNG",compress_level=6,pnginfo=meta)
    return path
