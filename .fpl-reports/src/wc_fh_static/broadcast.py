"""Static WC-FH board, copied from the pinned WC-FH broadcast renderer.

Only the still-image entry point is included. The internal video slide counter
is omitted because Telegram applies its own permanent report number.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageChops, ImageFont
from .model import BUDGET

def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    paths = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
        if bold else
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    )
    for path in paths:
        if Path(path).is_file():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


W,H = 3840,2160
PANEL=(210,510,3630,1790)
ACCENTS={"Wildcard":(155,215,193),"Free Hit":(222,192,130)}

def scene_copy(plan):
    p = plan["players"]
    gw = plan["weeks"][0]
    chip = plan["chip"]
    lineup = plan["lineups"][0]
    byid = {x["id"]:x for x in p}
    cap = byid[lineup["captain_id"]]
    vice = byid[lineup["vice_captain_id"]]
    bench = [x for x in p if x["id"] not in {y["id"] for y in lineup["starting_xi"]}]
    horizon = f"GW{gw}–{plan['weeks'][-1]}" if chip == "Wildcard" else f"GW{gw} only"
    return [
        dict(title=f"GAMEWEEK {gw} | {chip.upper()}", subtitle=f"{horizon} · {plan['selection'].upper()} SELECTION",
             kind="overview", lines=[f"£{plan['cost']/10:.1f}m squad • £{(BUDGET-plan['cost'])/10:.1f}m remaining",
                 f"Opening XI: {lineup['formation']} • {lineup['captain_adjusted_xpts']:.1f} est. points incl. captain",
                 f"Captain: {cap['name']}   |   Vice: {vice['name']}",
                 "Official FPL next-round estimate; future rounds use fixture-adjusted form and points per game.",
                 "£100m purchase-price benchmark, not your personal selling-value budget."],
             narration=[f"Gameweek {gw}. Is the {chip} chip worth playing? Here is a complete fifteen-player comparison from FPL VORTEX.",
                        f"This {'rebuild covering '+str(len(plan['weeks']))+' rounds' if chip=='Wildcard' else 'one-round Free Hit'} costs {plan['cost']/10:.1f} million pounds under a one hundred million pound benchmark. "
                        "Your personal selling value may differ.",
                        f"The opening formation is {lineup['formation'].replace('-', ', ')}. {cap['name']} is the captain and {vice['name']} is the vice captain. "
                        "The next-round numbers come from official FPL estimates; later rounds are a transparent fixture-adjusted estimate, not a guaranteed return."]),
        dict(title="THE COMPLETE 15-PLAYER SQUAD", subtitle="LIVE PURCHASE PRICES • CURRENT OFFICIAL CLUBS",kind="squad",
             narration=[f"Here is the full {chip} squad, with two goalkeepers, five defenders, five midfielders and three forwards.",
                        *["The " + {"GK":"goalkeepers","DEF":"defenders","MID":"midfielders","FWD":"forwards"}[position]
                          + " are " + ", ".join(f"{x['name']} of {x['club_name']}" for x in p if x["position"]==position) + "."
                          for position in ("GK","DEF","MID","FWD")],
                        "Keep the budget and the three-per-club limit in mind. Every purchase price is taken from the live official snapshot."]),
        dict(title="STARTING XI & CAPTAINCY", subtitle=f"GW{gw} • {lineup['formation']} • BENCH SHOWN BELOW",kind="pitch",
             narration=[f"For Gameweek {gw}, this is the suggested starting eleven. The captaincy goes to {cap['name']} based on the available next-round estimate.",
                        *[{"GK":"In goal, ","DEF":"At the back, ","MID":"In midfield, ","FWD":"Up front, "}
                          [position]+", ".join(x["name"] for x in lineup["starting_xi"] if x["position"]==position)+"."
                          for position in ("GK","DEF","MID","FWD")],
                        "On the bench: "+", ".join(x["name"] for x in bench)+". Check late fitness news before committing."]),
        dict(title="WILDCARD ROADMAP" if chip=="Wildcard" else "FREE HIT FINAL CHECK",
             subtitle="WEEKLY ESTIMATES • CAPTAIN INCLUDED" if chip=="Wildcard" else "ONE-WEEK FIXTURE AND AVAILABILITY CHECK",
             kind="roadmap", lines=[f"GW{x['gameweek']}  |  {x['formation']}  |  C: {byid[x['captain_id']]['name']}  |  {x['captain_adjusted_xpts']:.1f} est. pts"
                                      for x in plan["lineups"]]
                  + ["Check injury updates and your actual budget before the deadline.",
                     "Follow FPL VORTEX for the next evidence-led briefing."],
             narration=[("For a Wildcard, consider the squad beyond this week. The following are fixture-adjusted estimates, not the original notebook model."
                         if chip=="Wildcard" else "The Free Hit is a one-week decision. Do not treat this team as a long-term rebuild."),
                        *[f"Gameweek {x['gameweek']}: {byid[x['captain_id']]['name']} is the suggested captain, with {x['captain_adjusted_xpts']:.1f} estimated points including the captain."
                          for x in plan["lineups"]],
                        "Check the latest team news and official deadline. Thanks for watching FPL VORTEX."]),
    ]

def graphic(master, destination, plan, scene, index):
    with Image.open(master) as src:
        image=src.convert("RGB").resize((W,H),Image.Resampling.LANCZOS)
    original=image.copy()
    d=ImageDraw.Draw(image)
    accent=ACCENTS[plan["chip"]]
    def text(x,y,value,size=50,maxw=1000,anchor="lt",color=(245,248,252),bold=True):
        value=str(value)
        while size>28 and d.textlength(value,font=_font(size,bold))>maxw:
            size-=2
        f=_font(size,bold)
        if d.textlength(value,font=f)>maxw:
            raise ValueError("Graphic text does not fit: "+value)
        d.text((x,y),value,font=f,fill=color,anchor=anchor)
    d.rounded_rectangle(PANEL,radius=45,fill=(10,18,28),outline=accent,width=5)
    text(290,550,scene["subtitle"],50,2900,color=accent)
    text(290,625,scene["title"],100,3180)
    d.line((290,755,3550,755),fill=accent,width=3)
    def card(x,y,width,height,player,captain=False,vice=False):
        d.rounded_rectangle((x,y,x+width,y+height),radius=24,fill=(23,36,49),outline=accent,width=3)
        text(x+width/2,y+18,player["name"]+(" (C)" if captain else " (VC)" if vice else ""),56,width-35,anchor="mt")
        text(x+width/2,y+90,f"{player['club']} • £{player['price_tenths']/10:.1f}m",42,width-35,anchor="mt",color=accent)
    if scene["kind"]=="squad":
        for row,position in enumerate(("GK","DEF","MID","FWD")):
            players=[p for p in plan["players"] if p["position"]==position]
            text(305,805+row*220,position,54,240,color=accent)
            for col,p in enumerate(players):
                card(615+col*575,790+row*220,550,165,p)
    elif scene["kind"]=="pitch":
        xi=plan["lineups"][0]
        d.rounded_rectangle((300,785,2470,1645),radius=30,fill=(17,62,55),outline=(126,178,150),width=4)
        d.line((300,1215,2470,1215),fill=(126,178,150),width=3)
        for row,pos in enumerate(("GK","DEF","MID","FWD")):
            players=[p for p in xi["starting_xi"] if p["position"]==pos]
            for col,p in enumerate(players):
                x=int(1385+(col-(len(players)-1)/2)*410-195)
                card(x,804+row*205,390,145,p,p["id"]==xi["captain_id"],p["id"]==xi["vice_captain_id"])
        text(2530,805,"BENCH",56,950,color=accent)
        bench=[p for p in plan["players"] if p["id"] not in {q["id"] for q in xi["starting_xi"]}]
        for row,p in enumerate(bench):
            card(2520,885+row*185,1010,145,p)
    else:
        lines=scene["lines"]
        step=min(155,850//len(lines))
        for row,line in enumerate(lines):
            y=800+row*step
            d.rounded_rectangle((290,y,3550,y+step-10),radius=16,fill=(22,34,47))
            text(330,y+18,line,58,3100,bold=row==0)
    d.rounded_rectangle((290,1735,3550,1750),radius=6,fill=(55,65,77))
    # Check the entire immutable exterior, not just four pixels.
    for box in ((0,0,W,PANEL[1]),(0,PANEL[3]+1,W,H),(0,PANEL[1],PANEL[0],PANEL[3]+1),(PANEL[2]+1,PANEL[1],W,PANEL[3]+1)):
        if ImageChops.difference(image.crop(box),original.crop(box)).getbbox():
            raise RuntimeError("Original artwork outside the content area changed")
    destination.parent.mkdir(parents=True,exist_ok=True)
    image.save(destination,"PNG")
    return destination

