"""#21: official flags and observed minutes, not a press report or a confirmed XI."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .autonomous_content import retrying_session
from .graphic_numbers import updated_label

NUMBER = updated_label("thu-injuries")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .recommendations import get_history
from .wed_most_sold import _asset, _font, FDR

TITLE = "Injury & Availability Update"
FLAGS = {"i":"Injured", "s":"Suspended", "d":"Doubt"}


def _recent(snapshot, p, session):
    club = p["team"]
    matches = sorted((f for f in snapshot.fixtures if f.get("finished") is True
                      and f.get("kickoff_time") and club in (f.get("team_h"), f.get("team_a"))),
                     key=lambda f:(f["kickoff_time"],f["id"]))[-3:]
    if len(matches) != 3:
        return None
    history = {h["fixture"]:h for h in get_history(p["id"],session) if h.get("fixture")}
    rows = [history.get(f["id"],{}) for f in matches]
    if any(r.get("starts") != 1 or type(r.get("minutes")) != int or not 60 <= r["minutes"] <= 90 for r in rows):
        return None
    return [r["minutes"] for r in rows]


def build(snapshot, now):
    gw = snapshot.gameweek()
    if not gw or not snapshot.fixtures:
        raise ValueError("Official upcoming event and fixtures required")
    weeks = [w for w in range(gw,min(gw+2,38)+1)]
    pools = {"injuries":[], "doubts":[], "available":[]}
    def row(p):
        fixtures = [[list(f[:3]) for f in snapshot.fixtures_for_gameweek(p,w)] for w in weeks]
        if any(f[0]=="TBD" or f[2] not in range(1,6) for group in fixtures for f in group):
            raise ValueError("Incomplete official fixture data")
        pos = {1:"GK",2:"DEF",3:"MID",4:"FWD"}.get(p.get("element_type"))
        cost = p.get("now_cost")
        role = f"{pos} • £{cost/10:.1f}m" if pos and type(cost) is int and cost>0 else ""
        return dict(id=p["id"],name=snapshot.name(p),club=snapshot.team(p),photo=snapshot.photo_code(p),
                    crest=snapshot.team_code(p),fixtures=fixtures,role=role)
    players = sorted((p for p in snapshot.players if snapshot.photo_code(p) and snapshot.team_code(p)),
                     key=lambda p:(-float(p.get("selected_by_percent") or 0),p["id"]))
    for p in players:
        status = p.get("status"); news = (p.get("news") or "").strip()
        if status not in FLAGS or not news:
            continue
        group="doubts" if status=="d" else "injuries"
        if len(pools[group]) < (3 if group=="doubts" else 6):
            pools[group].append(dict(row(p),status=FLAGS[status],news=news))
    candidates = [p for p in players if p.get("status")=="a" and p.get("chance_of_playing_next_round") in (100,None)
                  and (p.get("starts") or 0)>=3 and snapshot.fixtures_for_gameweek(p,gw)]
    with retrying_session() as session:
        for p in candidates[:36]:
            minutes = _recent(snapshot,p,session)
            if minutes:
                pools["available"].append(dict(row(p),minutes=minutes,starts=3))
            if len(pools["available"]) == 6:
                break
    if not pools["available"]:
        raise ValueError("No verified recent starters; hold the board")
    lead=pools["available"][0]["name"]
    cap=(f"{NUMBER} • GW{gw} | {TITLE}\nCheck the official flags before making a transfer. {lead} started all three "
         "of their club’s last league matches. That’s evidence of a role, not a confirmed lineup. "
         "Follow @FPLVORTEXM on X for FPL updates.\n#FPL #FPLTeamNews #FantasyPremierLeague")
    return {"title":TITLE,"caption":cap,"facts":dict(weeks=weeks,**pools)}


def render(board,snapshot,path):
    verify_exact_master()
    facts=board["facts"]; weeks=facts["weeks"]
    rows=sum((facts[k] for k in ("injuries","doubts","available")),[])
    keys={("photo",r["photo"]) for r in rows}|{("crest",r["crest"]) for r in rows}
    with ThreadPoolExecutor(max_workers=8) as pool:
        media=dict(pool.map(_asset,sorted(keys)))
    with Image.open(MASTER) as src:
        im=src.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im)
    def txt(x,y,w,text,size,color="#FFFFFF"):
        while size>23 and d.textlength(text,font=_font(size))>w: size-=3
        d.text((x,y),text,font=_font(size),fill=color,anchor="lm")
    def panel(x,y,w,h,fill):
        d.rounded_rectangle((x,y,x+w,y+h),radius=26,fill=fill)
    panel(1570,34,4540,503,"#10203A")
    txt(1690,192,4320,board["title"].upper(),205)
    txt(1690,422,4320,f"{NUMBER}   •   GW{weeks[0]}   /   OFFICIAL FPL FLAGS + MATCH RECORDS",94,"#98EBFF")
    def section(x,y,w,name,color):
        panel(x,y,w,168,color);txt(x+56,y+84,w-100,name,101)
    def identity(r,x,y,h):
        contain(im,media["photo",r["photo"]],(x+12,y+3,260,h-6),bottom=True,crop_alpha=True)
        contain(im,media["crest",r["crest"]],(x+282,y+24,114,115),crop_alpha=True)
        txt(x+420,y+76,1510,r["name"],108)
    def fixture_badges(r,x,y,width,height,font_size):
        width=width//len(weeks)
        for j,(week,group) in enumerate(zip(weeks,r["fixtures"],strict=True)):
            for k,(opp,venue,level) in enumerate(group or [("—","",None)]):
                ww=(width-14)/max(1,len(group)); xx=x+j*width+k*ww
                bg,fg=FDR[level]
                panel(xx,y,ww-5,height,bg)
                txt(xx+19,y+height/2,ww-39,f"{week}: {opp} {venue}"+(f" · {level}" if level else ""),font_size,fg)
    for group,y,n,h,color in (("injuries",610,"INJURED / SUSPENDED",300,"#82334D"),("doubts",2620,"FITNESS DOUBTS",300,"#775C25")):
        x=102; w=3488; section(x,y,w,n,color)
        if not facts[group]: txt(x+70,y+320,w-140,"No current FPL flags with published news",83)
        for i,r in enumerate(facts[group]):
            top=y+180+i*(h+5);panel(x,top,w,h,"#192E49");identity(r,x,top,h)
            txt(x+2020,top+75,1370,"   •   ".join(filter(None,(r["club"],r.get("role"),r["status"]))),75,"#FFD98A")
            note=r["news"]; words=note.split(); lines=[""]
            for word in words:
                if lines[-1] and d.textlength(lines[-1]+" "+word,font=_font(70))>2910:
                    lines.append("")
                lines[-1]=(lines[-1]+" "+word).strip()
            for j,line in enumerate(lines[:2]):
                if j==1 and len(lines)>2: line=line.rstrip(" .")+"…"
                txt(x+420,top+142+j*58,2970,line,62)
            fixture_badges(r,x+420,top+230,w-457,58,58)
    x=3640;w=3928
    section(x,610,w,"AVAILABLE   /   RECENT STARTERS","#176254")
    for i,r in enumerate(facts["available"]):
        y=802+i*470;panel(x,y,w,451,"#172F48");identity(r,x,y,430)
        txt(x+1950,y+78,w-2010,"   •   ".join(filter(None,(r["club"],r.get("role"),"3/3 STARTS"))),86,"#97E9C3")
        mins="  /  ".join(map(str,r["minutes"]))
        txt(x+420,y+193,w-470,"LAST THREE:  "+mins+" MIN",80,"#BDD5E5")
        fixture_badges(r,x+420,y+270,w-465,143,77)
    stamp=snapshot.fetched_at.astimezone(ZoneInfo("America/New_York")).strftime("%b %d, %H:%M %Z")
    txt(148,3845,7370,"Official FPL as of "+stamp+"   •   Fixtures: gameweek, opponent, venue, FDR   •   Recent starts do not confirm the next XI.",83)
    approved_social_footer(im)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo();meta.add_text("vortex_graphic_number",NUMBER)
    im.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        im.quantize(colors=256,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).save(path,format="PNG",compress_level=9,pnginfo=meta)
    if path.stat().st_size>8_000_000: raise ValueError("8K graphic exceeds delivery limit")
    return path
