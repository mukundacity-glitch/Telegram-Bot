"""Thursday #19: season awarded bonus, with the last ten completed GW returns."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .autonomous_content import retrying_session
from .graphic_numbers import updated_label

NUMBER = updated_label("thu-bonus")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .saturday_boards import build_bonus
from .wed_most_sold import _asset, _font


def build(snapshot, now):
    with retrying_session() as session:
        plan = build_bonus(SimpleNamespace(task="bonus-magnets", edition="thursday"), snapshot, session)
    rows = []
    for p, result in zip(plan.players, plan.extra["rows"], strict=True):
        code, crest = snapshot.photo_code(p), snapshot.team_code(p)
        if not (code and crest):
            raise ValueError("Missing official player or club media identifier")
        rows.append(dict(id=p["id"], name=snapshot.name(p), club=snapshot.team(p),
                         photo_code=code, team_code=crest, **result))
    lead = rows[0]
    cap = (f"{NUMBER} • FPL Bonus Magnets | GW1–{plan.gw}\n"
           f"{lead['name']} ranks first with {lead['total']} awarded bonus points. "
           "Which of the top ten keeps collecting the extras? Follow @FPLVORTEXM on X for the next board.\n"
           "#FPL #FPLBonus #FantasyPremierLeague")
    return {"title":plan.title, "caption":cap, "facts":{"through":plan.gw,"weeks":plan.extra["weeks"],"rows":rows}}


def render(board, snapshot, path):
    verify_exact_master()
    data=board["facts"]; weeks,rows=data["weeks"],data["rows"]
    keys={("photo",r["photo_code"]) for r in rows}|{("crest",r["team_code"]) for r in rows}
    with ThreadPoolExecutor(max_workers=8) as workers:
        assets=dict(workers.map(_asset,sorted(keys)))
    with Image.open(MASTER) as master:
        im=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im)
    def txt(s,x,y,w,h,size,fg="#FFFFFF",left=False):
        s=str(s)
        while size>24 and d.textlength(s,font=_font(size))>w-24: size-=3
        d.text((x+12 if left else x+w/2,y+h/2),s,fill=fg,font=_font(size),anchor="lm" if left else "mm")
    d.rounded_rectangle((1530,34,6150,542),radius=62,fill="#101D39")
    txt(board["title"].upper(),1540,36,4600,312,226)
    txt(f"{NUMBER}   •   GW1–{data['through']}   •   450+ MINUTES",1550,345,4580,154,99,"#91ECFF")
    xmin,detail,grid,end=103,2240,6790,7577
    col=(grid-detail)/len(weeks)
    d.rectangle((xmin,600,end,838),fill="#124357")
    txt("RANK   /   PLAYER",xmin,600,detail-xmin,238,103)
    for j,gw in enumerate(weeks):
        txt(f"GW{gw}",detail+j*col,600,col,238,108)
    txt("SEASON",grid,600,end-grid,238,102,"#FFDD85")
    for i,r in enumerate(rows):
        y=850+i*294; h=286
        d.rounded_rectangle((xmin,y,end,y+h),radius=25,fill="#142842" if i%2==0 else "#1B3451")
        txt(i+1,xmin,y,220,h,111,"#FFDC80")
        contain(im,assets["photo",r["photo_code"]],(335,y+7,292,h-14),bottom=True,crop_alpha=True)
        contain(im,assets["crest",r["team_code"]],(657,y+48,165,h-96),crop_alpha=True)
        txt(r["name"],866,y,detail-888,h,145,left=True)
        for j,v in enumerate(r["timeline"]):
            x=detail+j*col
            if v:
                d.rounded_rectangle((x+21,y+34,x+col-21,y+h-34),radius=30,fill="#116653")
            txt("—" if v is None else v,x,y,col,h,145,"#A5B8C8" if v is None or v==0 else "#FFFFFF")
        txt(r["total"],grid,y,end-grid,h,175,"#FFE29B")
    txt(f"Grid: GW{weeks[0]}–{weeks[-1]}  •  — no appearance  •  0 played, no bonus  •  Season totals: GW1–{data['through']}  •  Ties: FPL points",xmin,3801,end-xmin,140,77,"#EFFAFF")
    approved_social_footer(im)
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo(); meta.add_text("vortex_graphic_number",NUMBER)
    im.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        im.quantize(colors=256,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).save(path,format="PNG",compress_level=9,pnginfo=meta)
    if path.stat().st_size>8_000_000: raise ValueError("8K graphic exceeds delivery limit")
    return path
