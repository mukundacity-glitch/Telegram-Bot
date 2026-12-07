"""Approved-template 8K Value Board, with a legal XI, bench and market context."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageOps
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .matchup import _image_from_url
from .press_graphic import _crest, _portrait
from .press_roundup_board import SIZE, face
from .publishing_window import ZONE
from .value_xi import MODEL_LABEL
from .wildcard import POSITION_LABEL, QUOTAS


def portrait(player):
    with requests.Session() as client:
        code=player["code"]
        image=_image_from_url(client,f"https://resources.premierleague.com/premierleague25/photos/players/110x140/{code}.png")
    return image if image is not None else _portrait(player)


def render(plan,snapshot,output, *, crest_fetch=_crest, portrait_fetch=portrait):
    data=plan.extra
    roster={p["id"]:p for p in plan.players}
    xi,bench=data["xi"],data["bench"]
    if (len(xi)!=11 or len(bench)!=4 or set(xi)&set(bench) or set(xi+bench)!=set(roster)
            or Counter(p["element_type"] for p in roster.values())!=QUOTAS
            or roster[bench[0]]["element_type"]!=1 or data["captain"] not in xi
            or data["vice"] not in xi or data["captain"]==data["vice"]):
        raise ValueError("Value Board XI/bench integrity failed")
    verify_exact_master()
    with Image.open(MASTER) as source:
        canvas=source.convert("RGB").resize(SIZE,Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(canvas)
    gold,cyan,mint,white="#ffda73","#63dcff","#65edb1","#f3f8ff"
    def px(a): return tuple(round(v*4) for v in a)
    def rect(a,fill,edge=None,r=14,w=2): d.rounded_rectangle(px(a),radius=r*4,fill=fill,outline=edge,width=w*4)
    def line(a,color,width=2): d.line(px(a),fill=color,width=width*4)
    def label(x,y,s,w,size,fill=white,align="lt"):
        s=str(s)
        while size>15 and d.textlength(s,font=face(size))>w*4: size-=1
        if d.textlength(s,font=face(size))>w*4:
            while s and d.textlength(s+"…",font=face(size))>w*4: s=s[:-1]
            s=s.rstrip()+"…"
        d.text(px((x,y)),s,font=face(size),fill=fill,anchor=align)
    def badge(im,box,head=False):
        im=im.convert("RGBA")
        im=im.crop(im.getbbox())
        if head: im=im.crop((0,0,im.width,max(1,round(im.height*.62))))
        x,y,r,b=px(box)
        im=ImageOps.contain(im,(r-x,b-y),Image.Resampling.LANCZOS)
        canvas.paste(im,(x+(r-x-im.width)//2,y+(b-y-im.height)//2),im)

    def asset_check(im): return im is not None and im.convert("RGBA").getbbox()
    club_ids=sorted({p["team"] for p in roster.values()})
    with ThreadPoolExecutor(max_workers=8) as pool:
        c_future={t:pool.submit(crest_fetch,snapshot.teams[t]) for t in club_ids}
        p_future={i:pool.submit(portrait_fetch,p) for i,p in roster.items()}
        crests={t:f.result() for t,f in c_future.items()}
        photos={i:f.result() for i,f in p_future.items()}
    if not all(map(asset_check,(*crests.values(),*photos.values()))):
        raise ValueError("Official player portrait or team logo missing; Value Board held")

    rect((418,12,1502,143),"#0d1937","#3299c8",15)
    label(960,23,"VALUE BOARD  •  RECOMMENDED XI",1030,65,white,"mt")
    deadline=datetime.fromisoformat(data["deadline"]).astimezone(ZONE).strftime("%a %d %b, %I:%M %p ET")
    label(960,96,f"GW{plan.gw} ONLY   |   FPL DEADLINE {deadline}",1030,34,gold,"mt")

    rect((34,158,1272,804),"#103e31","#59d6a3",18)
    for j in range(8):
        y=176+j*76
        d.rectangle(px((49,y,1257,y+75)),fill="#1b6044" if j%2 else "#1a523c")
    d.rectangle(px((50,176,1256,783)),outline="#7fc0a1",width=10)
    line((50,479,1256,479),"#7fc0a1")
    d.ellipse(px((590,416,714,540)),outline="#80bba0",width=9)
    d.rectangle(px((483,176,820,263)),outline="#80bba0",width=9)
    d.rectangle(px((483,696,820,783)),outline="#80bba0",width=9)
    pos_value="xPts" if data["method"]==MODEL_LABEL else "proj pts"
    def card(i,x,y,w=214,h=142,bench_tag=None):
        p=roster[i];row=data["values"][str(i)]
        tag=bench_tag or ("C" if i==data["captain"] else "VC" if i==data["vice"] else POSITION_LABEL[p["element_type"]])
        accent=gold if tag in ("C","VC") else cyan
        rect((x,y,x+w,y+h),"#101d35",accent if tag in ("C","VC") else "#527895",10)
        badge(photos[i],(x+w/2-32,y+3,x+w/2+32,y+65),True)
        badge(crests[p["team"]],(x+w-57,y+10,x+w-15,y+52))
        label(x+10,y+14,tag,76 if tag == "RES GK" else 45,20,accent)
        label(x+w/2,y+65,snapshot.name(p),w-15,30,white,"mt")
        matches=" + ".join(f"{f['opponent']} {f['side']} · {f['fdr']}" for f in row["fixtures"])
        label(x+w/2,y+97,matches,w-14,20,"#bfd3e4","mt")
        label(x+w/2,y+118,f"{row['points']:.2f} {pos_value}",w-14,25,mint,"mt")
    for pos in QUOTAS:
        group=[i for i in xi if roster[i]["element_type"]==pos]
        w, gap=214,12
        start=653-(len(group)*w+(len(group)-1)*gap)/2
        for j,i in enumerate(group):
            card(i,start+j*(w+gap),182+(pos-1)*151)
    rect((34,815,1272,971),"#101f35","#4e8fa8",14)
    for j,i in enumerate(bench):
        card(i,74+j*301,821,256,143,bench_tag="RES GK" if j==0 else "B"+str(j))

    x, r =1290,1885
    rect((x,158,r,971),"#102041","#42bded",18)
    label(1316,176,"DECISION SUMMARY",540,44,cyan)
    label(1316,234,f"{data['total']:.2f}",280,82,mint)
    label(1515,260,"PROJECTED XI TOTAL",345,32,gold)
    label(1317,324,"Captain counted twice • No hypothetical hits",546,25,"#bcd4e8")
    label(1317,365,f"{data['formation']} FORMATION     |     £{data['cost']/10:.1f}m SQUAD",546,31)
    line((1316,415,1856,415),"#41637d")
    label(1316,433,"CAPTAINCY",540,37,cyan)
    label(1317,482,f"C   {snapshot.name(roster[data['captain']])}",542,32,gold)
    label(1317,523,f"VC  {snapshot.name(roster[data['vice']])}",542,32,white)
    line((1316,572,1856,572),"#41637d")
    label(1316,588,"MOST BOUGHT IN THIS XI",540,37,cyan)
    for pos in QUOTAS:
        i=data["trends"][str(pos)]
        p,row=roster[i],data["values"][str(i)]
        y=641+(pos-1)*52
        label(1317,y,POSITION_LABEL[pos],59,29,gold)
        label(1384,y,snapshot.name(p),237,29)
        label(1853,y,f"{row['bought']:,} IN",179,27,mint,"rt")
    label(1317,851,data["method"]+"  •  OFFICIAL TRANSFERS IN",545,27,gold)
    stamp=datetime.fromisoformat(data["data_at"]).astimezone(ZONE).strftime("%d %b, %I:%M %p ET")
    label(1317,892,f"Snapshot: {stamp}",545,24,"#bcd4e8")
    label(1317,925,"General squad, not account-specific moves",546,24,"#bcd4e8")
    approved_social_footer(canvas)
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    temp=output.with_suffix(".value.tmp.png")
    tags=PngInfo()
    tags.add_text("vortex_edition","value-xi")
    tags.add_text("vortex_gameweek",str(plan.gw))
    try:
        canvas.save(temp,format="PNG",pnginfo=tags,compress_level=7)
        if temp.stat().st_size>8_000_000:
            # Keep native 8K dimensions and fit the same dual-channel upload budget.
            canvas.quantize(colors=256,dither=Image.Dither.NONE).save(temp, format="PNG",pnginfo=tags,optimize=True)
        if temp.stat().st_size>8_000_000: raise ValueError("Native Value Board exceeds the upload limit")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return output
