"""Sunday #31. Article coverage and FPL status, never bookings alone, establish a ban."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlparse

import requests
from PIL import Image, ImageDraw

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("sun-suspension-watch")
from .comparison_board import contain
from .wed_most_sold import _asset, _font

TITLE = "Suspension Watch"
SOURCE = "https://www.premierleague.com/en/news/4425344"


def _plain(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())


def _norm(value):
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()))


def _bulletin(now):
    response = requests.get(SOURCE, timeout=24)
    response.raise_for_status()
    if urlparse(response.url).hostname not in {"www.premierleague.com", "premierleague.com"}:
        raise ValueError("Unverified suspension bulletin origin")
    return _parse(response.text, now)


def _parse(doc, now):
    dates = re.findall(r'<time\b[^>]*\bdatetime=["\']([^"\']+)', doc, re.I)
    published = None
    for value in dates:
        try:
            published = datetime.strptime(value, "%d %b %Y").date()
        except ValueError:
            try:
                published = datetime.fromisoformat(value.replace("Z", "+00:00")).date()
            except ValueError:
                continue
        break
    if not published or not 0 <= (now.astimezone(timezone.utc).date()-published).days <= 7:
        raise ValueError("Missing or stale official suspension bulletin")
    result = {}
    for table in re.findall(r'<table\b[^>]*>(.*?)</table>', doc, re.I | re.S):
        rows = [[_plain(cell) for cell in re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>', row, re.I|re.S)]
                for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', table, re.I|re.S)]
        if not rows:
            continue
        header = [_norm(col) for col in rows[0]]
        if header[:2] != ["player", "club"] or header[-1] not in ("suspended for","yellow cards"):
            continue
        if any(len(row)!=len(header) for row in rows[1:]):
            raise ValueError("Changed official suspension table format")
        result.setdefault(header[-1], []).extend(rows[1:])
    if not result.get("suspended for"):
        raise ValueError("No verified gameweek coverage; hold suspension board")
    return published.isoformat(), result


def _weeks(cell):
    # Full-match only: never interpret 'until', domestic cups, or conditional text.
    s=re.sub(r"gameweeks?|gws?", "", cell.lower()).strip()
    if not re.fullmatch(r"\d{1,2}(?:\s*(?:[-–—,&]|and)\s*\d{1,2})*",s):
        raise ValueError("Unrecognised official suspension period")
    weeks=set()
    for part in re.split(r"[,&#]|and",s):
        nums=list(map(int,re.findall(r"\d+",part)))
        if not 1 <= nums[0] <= nums[-1] <= 38: raise ValueError("Invalid ban period")
        weeks.update(range(nums[0],nums[-1]+1))
    return weeks


def _player(snapshot, row):
    name,club=row[:2]; norm=_norm(name)
    pool=[p for p in snapshot.players if snapshot.team(p)==club]
    exact=[p for p in pool if norm in {_norm(str(p.get("web_name") or "")),_norm(f"{p.get('first_name','')} {p.get('second_name','')}")}]
    # Bulletin names can omit middle names and additional family names.
    parts = norm.split()
    if not exact and len(parts) == 2:
        exact = [p for p in pool
                 if _norm(p.get("first_name") or "").split()[:1] == parts[:1]
                 and parts[1] in _norm(p.get("second_name") or "").split()]
    # Compound Spanish surnames and sporting aliases can differ across the two official sources.
    if not exact:
        exact=[p for p in pool if _norm(str(p.get("web_name") or "")) in {" ".join(norm.split()[i:]) for i in range(len(norm.split()))}]
    if len(exact)!=1: raise ValueError(f"Cannot uniquely verify {name} at {club}")
    return exact[0]


def build(snapshot,now):
    gw=snapshot.gameweek(); published,tables=_bulletin(now); banned=[]; watch=[]; ids=set()
    def rowinfo(row,p):
        fx=snapshot.fixtures_for_gameweek(p,gw)
        if not fx or fx[0][0]=="TBD": raise ValueError("Missing verified upcoming fixture")
        return dict(id=p["id"],name=row[0],club=row[1],photo_code=snapshot.photo_code(p),
                    team_code=snapshot.team_code(p),fixture=f"{fx[0][0]} ({fx[0][1]})")
    for row in tables["suspended for"]:
        if gw not in _weeks(row[-1]): continue
        p=_player(snapshot,row)
        if p.get("status")!="s" or p["id"] in ids: raise ValueError("Bulletin/FPL suspension mismatch")
        banned.append(rowinfo(row,p)); ids.add(p["id"])
    if not banned: raise ValueError(f"No verified suspension list for GW{gw}; not evidence of zero bans")
    for row in tables.get("yellow cards",[]):
        if not row[-1].isdigit() or int(row[-1]) not in (4, 9): continue
        # The watchlist is supplementary. Never relax verification for bans.
        try:
            p=_player(snapshot,row)
        except ValueError as error:
            print(f"Skipping unverified booking watch entry: {error}")
            continue
        if p["id"] in ids or p.get("status")!="a" or p.get("yellow_cards")!=int(row[-1]): continue
        matches=sum(1 for f in snapshot.fixtures if f.get("finished") and p["team"] in (f.get("team_h"),f.get("team_a")))
        if not matches or not ((int(row[-1])==4 and matches<19) or (int(row[-1])==9 and matches<32)): continue
        item=rowinfo(row,p); item["cards"]=int(row[-1]); watch.append(item); ids.add(p["id"])
    caption=(f"GW{gw} suspension check: {', '.join(p['name'] for p in banned)} "
             f"{'misses' if len(banned)==1 else 'miss'} league action. "
             "A player one booking away is not banned. Check your bench before locking in. "
             "#FPL #PremierLeague #FPLVortex")
    return dict(title=TITLE,caption=caption,facts=dict(gameweek=gw,banned=banned,watch=watch,updated=published,source=SOURCE))


def render(board,snapshot,path):
    f=board["facts"]; banned=f["banned"]; watch=f["watch"]
    if not 1<=len(banned)<=20: raise ValueError("Suspension board exceeds legible capacity")
    verify_exact_master()
    with Image.open(MASTER) as master: im=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im)
    def label(txt,box,size,col="#FFFFFF",align="lm"):
        x,y,w,h=box; txt=str(txt)
        while size>54 and d.textlength(txt,font=_font(size))>w-40: size-=4
        if d.textlength(txt,font=_font(size))>w-40: raise ValueError("Suspension board text exceeds bounds")
        d.text((x+22 if align=="lm" else x+w//2,y+h//2),txt,font=_font(size),fill=col,anchor=align)
    def panel(box,fill,stroke):
        x,y,w,h=box; d.rounded_rectangle((x,y,x+w,y+h),radius=44,fill=fill,outline=stroke,width=7)
    panel((1530,50,4620,480),"#10203E","#374C74")
    label(TITLE.upper(),(1550,48,4580,286),220,align="mm")
    label(f"{NUMBER}   •   GAMEWEEK {f['gameweek']}   •   DISCIPLINE DESK",(1550,328,4580,157),98,"#FFD25C","mm")
    lead=banned[0]
    keys={("photo",lead["photo_code"])}|{("crest",r["team_code"]) for r in banned}
    with ThreadPoolExecutor(max_workers=6) as pool: media=dict(pool.map(_asset,keys))
    panel((110,660,2500,2920),"#15233D","#DEB74B")
    label("PLAYER SPOTLIGHT",(170,725,2380,245),138,"#FFD25C","mm")
    contain(im,media["photo",lead["photo_code"]],(210,1000,2300,1640),bottom=True,crop_alpha=True)
    label(lead["name"],(160,2660,2390,315),200,align="mm")
    label(f"{lead['club']}   •   Next: {lead['fixture']}",(155,3020,2400,250),140,"#F8CD6C","mm")
    panel((2720,660,4840,2920),"#10203D","#B94059")
    label("CONFIRMED LEAGUE BANS",(2820,710,4550,265),166,"#FF8192")
    cols=2 if len(banned)>8 else 1; n=(len(banned)+cols-1)//cols; w=4620//cols; h=min(470,2450//n)
    for i,r in enumerate(banned):
        x=2815+(i//n)*w; y=1030+(i%n)*h
        panel((x,y,w-18,h-15),"#1A2C48","#394963")
        contain(im,media["crest",r["team_code"]],(x+30,y+22,min(215,h-60),h-62),crop_alpha=True)
        label(r["name"],(x+270,y+10,w-300,(h-45)//2),156)
        label(f"{r['club']}   •   Next: {r['fixture']}",(x+270,y+(h-45)//2,w-300,(h-30)//2),92,"#CAD8E5")
    panel((110,3650,7450,285),"#332D24","#D5A843")
    note=("One booking away, not banned: "+"  •  ".join(f"{r['name']} ({r['cards']})" for r in watch[:3])
          if watch else "Bookings alone do not confirm a ban. Injury doubts are not listed here.")
    label(note,(150,3660,7360,260),113,"#FFE2A3")
    approved_social_footer(im); path=Path(path); path.parent.mkdir(parents=True,exist_ok=True); im.save(path,"PNG"); return path
