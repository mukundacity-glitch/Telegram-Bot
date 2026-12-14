"""FPL VORTEX native 8K transfer news tiles in the approved brand master."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin


from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .matchup import _image_from_url, _media
from .winter_transfers import EDITION, club, key

CANVAS=(7680,4320)
LIMIT=8_000_000
ACCENTS={"Loan":"#76DFFE","Free transfer":"#FFD381",
         "Permanent":"#77F0B1","Confirmed transfer":"#A1E6C1"}



@lru_cache(maxsize=120)
def _font(n):
    return ImageFont.truetype(str(MASTER.parents[1]/"fonts/barlow-condensed/BarlowCondensed-Bold.ttf"),n)


def _asset(item):
    kind,code=item
    with requests.Session() as session:
        if kind=="crest":
            return item,_media(session,code,kind,{})
        for url in (
            f"https://resources.premierleague.com/premierleague25/photos/players/250x250/{code}.png",
            f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
        ):
            if image:=_image_from_url(session,url):
                return item,image
        return item,None

def lookup(rows,snapshot):
    teams={club(t["name"]):t for t in snapshot.teams.values()}
    teams.update({club(t.get("short_name","")):t for t in snapshot.teams.values()})
    def pkey(p):
        return key(f"{p.get('first_name','')} {p.get('second_name','')}".strip())
    output=[]
    for row in rows:
        src,dst=(teams.get(club(row[field])) for field in ("from","to"))
        matching=[p for p in snapshot.players
                  if pkey(p)==key(row["name"]) and p.get("team") in
                  {x["id"] for x in (src,dst) if x}]
        photo=snapshot.photo_code(matching[0]) if len(matching)==1 else None
        output.append({**row,"source_crest":src.get("code") if src else None,
                       "target_crest":dst.get("code") if dst else None,"photo":photo})
    return output


def render(rows,path,snapshot,*,archived=False):
    verify_exact_master()
    if not 1<=len(rows)<=6:
        raise ValueError("Invalid transfer tile count")
    rows=lookup(rows,snapshot)
    keys={(kind,r[field]) for r in rows for kind,field in (
        ("crest","source_crest"),("crest","target_crest"),("photo","photo")) if r[field]}
    def verified(k):
        try:
            return _asset(k)
        except (RuntimeError,ValueError,OSError):
            return k,None
    with ThreadPoolExecutor(max_workers=6) as pool:
        media=dict(pool.map(verified,sorted(keys)))
    with Image.open(MASTER) as master:
        art=master.convert("RGB").resize(CANVAS,Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(art)
    def box(x,y,w,h,fill,r=30,outline=None):
        d.rounded_rectangle((x,y,x+w,y+h),radius=r,fill=fill,outline=outline,width=4)

    def txt(s,x,y,w,n,ink="#F6FAFF",anchor="lm"):
        while d.textlength(s,font=_font(n))>w:
            n-=2
            if n<42:
                raise ValueError("Official transfer label is too long for the template")
        d.text((x,y),s,fill=ink,font=_font(n),anchor=anchor)

    navy,panel,muted="#0A162B","#162B44","#B8D4E3"
    box(1510,20,4665,480,navy,42)
    txt("CONFIRMED TRANSFER DESK",3840,165,4480,225,anchor="mm")
    txt(f"{EDITION}  •  " + ("ARCHIVE PREVIEW / NOT NEW" if archived else "PREMIER LEAGUE  •  CONFIRMED UPDATE"),
        3840,381,4450,120,"#82EBFC","mm")
    box(105,550,7470,3230,navy,42)
    n=len(rows)
    cols=1 if n in (1,3) else 2
    stack=(n+cols-1)//cols
    h=3060//stack
    w=7230//cols
    for i,r in enumerate(rows):
        x=175+(i%cols)*(w+56)
        y=615+(i//cols)*(h+32)
        accent=ACCENTS[r["kind"]]
        box(x,y,w,h,panel,43,"#35526B")
        box(x+24,y+64,17,h-128,accent,8)
        narrow=cols==2
        short=stack>=2
        left=x+103

        body=w-207
        k=min(1.0,h/1500)
        fontsize=lambda n: round(n*k)
        txt(r["kind"].upper(),left,y+int(h*.13),body,fontsize(124),accent)
        txt(r["name"].upper(),left,y+int(h*.30),body,fontsize(252))
        portrait=media.get(("photo",r["photo"]))
        if not narrow and not short and portrait:
            contain(art,portrait,(x+w-1900,y+850,1710,2000),crop_alpha=True,bottom=True)
        routewidth=body-1800 if not narrow and not short and portrait else body
        split=routewidth//2
        for j,(field,crest) in enumerate((("from","source_crest"),("to","target_crest"))):
            xx=left+j*split
            box(xx,y+int(h*.41),split-40,int(h*.26),"#213B59",28)
            badge=media.get(("crest",r[crest]))
            pad=44
            if badge:
                bsize=int(min(h*.18,210))
                contain(art,badge,(xx+44,y+int(h*.453),bsize,bsize),crop_alpha=True)
                pad+=bsize+31
            txt(field.upper(),xx+pad,y+int(h*.468),split-pad-73,fontsize(94),accent)
            txt(r[field],xx+pad,y+int(h*.58),split-pad-73,fontsize(158))
        txt("FEE",left,y+int(h*.755),routewidth,fontsize(91),muted)
        txt(r["fee"],left,y+int(h*.87),split-45,fontsize(144))
        txt("TERM",left+split,y+int(h*.755),split-45,fontsize(91),muted)
        txt(r["term"],left+split,y+int(h*.87),split-45,fontsize(144))
    txt("Source: FotMob Confirmed  •  Fees shown only when listed  •  Market values excluded",
        3840,3850,7280,93,muted,"mm")
    approved_social_footer(art)
    path=Path(path)
    meta=PngImagePlugin.PngInfo()
    meta.add_text("vortex_edition","confirmed-transfer-desk")
    meta.add_text("vortex_graphic_number",EDITION)
    art.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>LIMIT:
        art.quantize(colors=256,dither=Image.Dither.NONE).save(path,format="PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size>LIMIT:
        raise ValueError("Transfer desk could not fit the approved upload limit")
    with Image.open(path) as im:
        if im.size!=CANVAS or im.format!="PNG":
            raise ValueError("Unexpected transfer board dimensions")
        im.verify()
    return path


def render_status(path,since,checked):
    """Native branded weekly status; no fabricated transaction tiles."""
    verify_exact_master()
    with Image.open(MASTER) as master:
        art=master.convert("RGB").resize(CANVAS,Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(art)
    d.rounded_rectangle((1510,20,6175,500),42,fill="#0A162B")
    d.rounded_rectangle((105,550,7575,3780),42,fill="#162B44")
    def center(text,y,size,color="#F6FAFF"):
        while d.textlength(text,font=_font(size))>7000:
            size-=2
        d.text((3840,y),text,font=_font(size),fill=color,anchor="mm")
    center("CONFIRMED TRANSFER DESK",180,220)
    center(EDITION+" • WEEKLY STATUS",390,120,"#82EBFC")
    center("NO CONFIRMED MOVES LISTED",1450,350,"#77F0B1")
    center("Permanent and loan deals • FotMob Confirmed",1950,185)
    center(f"Checked {since:%d %b} – {checked:%d %b %Y}",2470,190)
    center("Official FPL roster checked • Rumours excluded",2980,155,"#B8D4E3")
    center("New confirmed moves will be reported separately.",3420,145)
    approved_social_footer(art)
    path=Path(path)
    meta=PngImagePlugin.PngInfo()
    meta.add_text("vortex_edition","confirmed-transfer-desk")
    meta.add_text("vortex_graphic_number",EDITION)
    art.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>LIMIT:
        art.quantize(colors=256,dither=Image.Dither.NONE).save(path,format="PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size>LIMIT:
        raise ValueError("Weekly transfer status exceeds upload limit")
    return path
