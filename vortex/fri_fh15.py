"""The user's approved GW15 model snapshot, rebuilt in the VORTEX master."""
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("fri-fh-spotlight")
from .fpl import upcoming_deadline
from .wed_most_sold import _font

GAMEWEEK = 15
SNAPSHOT_DATE = "07 Dec 2026"
CAPTION = ("My FH15 model projects 60.4 points with Haaland (C). Groß (5.1 xPts), Barnes (5.0) "
           "and Gibbs-White (4.9) make the cut, but no United attackers. Would you trust the numbers "
           "or triple up on United? #FPL #FPLCommunity #FPLVortex")
TITLE = "GW15 Free Hit Picks"
# A user-provided editorial snapshot, not recalculated xPts or a team upload.
# Order, rounded metric labels and displayed prices are retained verbatim.
# (official ID, name, club, position, opponent, venue, price, xMin, metric type, metric, xPts, role)
ROWS = (
    (411,"Erling Haaland","MCI","FWD","CHE","H","15.8","88","xGI / 90","0.78","5.8","CAPTAIN"),
    (379,"Alexander Isak","LIV","FWD","LEE","H","9.4","86","xGI / 90","0.68","5.3","VICE CAPT."),
    (124,"Pascal Groß","BHA","MID","EVE","H","6.4","88","xGI / 90","0.53","5.1",""),
    (4,"Gabriel Magalhães","ARS","DEF","BOU","H","8.2","88","CS ODDS","44%","5.1",""),
    (453,"Harvey Barnes","NEW","MID","IPS","A","6.4","87","xGI / 90","0.45","5.0",""),
    (480,"Morgan Gibbs-White","NFO","MID","SUN","A","7.9","88","xGI / 90","0.61","4.9",""),
    (249,"Thierno Barry","EVE","FWD","BHA","A","5.7","80","xGI / 90","0.74","4.9",""),
    (115,"Maxim De Cuyper","BHA","DEF","EVE","H","5.7","79","CS ODDS","28%","4.9",""),
    (366,"Florian Wirtz","LIV","MID","LEE","H","8.0","85","xGI / 90","0.44","4.7",""),
    (449,"Lewis Hall","NEW","DEF","IPS","A","5.2","88","CS ODDS","39%","4.7",""),
)
CLUB_COLOR = {"MCI":"#75d9f5","LIV":"#ff858c","BHA":"#83b4ff","ARS":"#ff8687",
              "NEW":"#e1ebf5","NFO":"#ff8086","EVE":"#94aaff"}


def build(snapshot,now):
    deadline=upcoming_deadline(snapshot)
    if snapshot.gameweek()!=GAMEWEEK or deadline is None or deadline<=now:
        raise ValueError("This user-approved GW15 graphic is not valid for a different or closed gameweek")
    roster={p["id"]:p for p in snapshot.players}
    positions={2:"DEF",3:"MID",4:"FWD"}
    for pid,name,team,pos,opp,venue,*_ in ROWS:
        p=roster.get(pid)
        if p is None or p["team"] not in snapshot.teams or snapshot.teams[p["team"]]["short_name"]!=team:
            raise ValueError(f"Official roster no longer matches the approved snapshot for {name}")
        fixtures=snapshot.fixtures_for_gameweek(p,GAMEWEEK)
        if (len(fixtures)!=1 or fixtures[0][:2]!=(opp,venue) or positions.get(p.get("element_type"))!=pos):
            raise ValueError(f"Official fixtures no longer match the approved snapshot for {name}")
    return {"title":TITLE,"caption":CAPTION,"facts":{"gw":GAMEWEEK,"snapshot":SNAPSHOT_DATE,
            "rows":ROWS,"squad_xpts":"60.4","budget":"£100.0m","united":"0 picks","approval":"user-provided-model"}}


def render(board,snapshot,path):
    verify_exact_master()
    facts=board["facts"]; rows=facts["rows"]
    if len(rows)!=10 or facts["gw"]!=GAMEWEEK or tuple(tuple(r) for r in rows)!=ROWS:
        raise ValueError("Only the approved ten-card GW15 snapshot can use this edition")
    with Image.open(MASTER) as master:
        canvas=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(canvas)
    white,mint,muted,blue="#f1f9fc","#65eaaa","#bdd2de","#99d6ed"
    def rect(x,y,w,h,fill,r=22,outline=None):
        d.rounded_rectangle((x,y,x+w,y+h),radius=r,fill=fill,outline=outline,width=4)
    def text(x,y,w,t,s,c=white,anchor="lm"):
        while s>47 and d.textlength(t,font=_font(s))>w:s-=3
        d.text((x,y),t,font=_font(s),fill=c,anchor=anchor)
    rect(1510,20,4670,474,"#0b1e2b",38)
    text(3840,167,4350,"GW15 FREE HIT PICKS",250,white,"mm")
    text(3840,385,4380,f"{NUMBER}   •   MODEL XI   •   TEN OUTFIELD PICKS   •   ONE GAMEWEEK",103,blue,"mm")
    # Keep the three right-aligned cards from the reference, inside the masthead layout.
    rect(113,560,3590,365,"#102a38",42,"#356176")
    text(190,648,3350,"FPL VORTEX / MODEL BOARD",142,mint)
    text(190,795,3420,"Outfield starters shown   •   Captain included in the squad total",90,muted)
    for x,label,value,note in ((3790,"SQUAD xPTS",facts["squad_xpts"],"Including captain"),
                       (5035,"BUDGET",facts["budget"],"15-player squad"),
                       (6280,"MAN UTD",facts["united"],"In selected XI")):
        rect(x,560,1215,365,"#102a38",42,"#356176")
        text(x+68,637,1070,label,91,muted)
        text(x+68,763,1070,value,167,mint)
        text(x+70,871,1070,note,79,white)
    for col in (0,1):
        x=113+col*3760
        rect(x,971,3688,109,"#102a38",22)
        text(x+35,1025,2180,("01–05" if col==0 else "06–10")+" / OUTFIELD PICKS",100,blue)
        text(x+3520,1025,1080,"EXPECTED POINTS",94,mint,"rm")
        for i,row in enumerate(rows[col*5:(col+1)*5]):
            _,name,team,pos,opp,venue,price,mins,metric,value,points,role=row
            y=1115+i*522
            color=CLUB_COLOR[team]
            rect(x,y,3688,474,"#102633",39,"#335871")
            rect(x,y+35,18,404,color,7)
            rect(x+78,y+66,364,330,"#1d3a48",32)
            text(x+260,y+172,321,team,124,color,"mm")
            text(x+260,y+284,320,pos,96,white,"mm")
            text(x+515,y+93,2350,name,147,white)
            text(x+515,y+221,1390,f"vs {opp} • {'HOME' if venue=='H' else 'AWAY'}",98,muted)
            if role:
                rect(x+515,y+309,627,108,"#205749" if role=="CAPTAIN" else "#25475b",20)
                text(x+829,y+362,600,role,78,mint if role=="CAPTAIN" else blue,"mm")
            for dx,w,label,number in ((1765,340,"PRICE","£"+price+"m"),(2155,300,"xMINS",mins),(2570,391,metric,value)):
                text(x+dx,y+214,w,label,82,muted,"mm")
                text(x+dx,y+340,w,number,126,white,"mm")
            rect(x+2992,y+44,644,383,"#153d39",45)
            text(x+3314,y+131,610,"xPTS",104,mint,"mm")
            text(x+3314,y+277,610,points,214,mint,"mm")
    rect(112,3720,7457,212,"#10283a",25)
    text(182,3784,7300,"MODEL INSIGHT   •   NO UNITED ATTACKERS IN THE SELECTED FH15 SQUAD",102,mint)
    text(182,3887,7300,"FPL VORTEX • Model snapshot: "+SNAPSHOT_DATE+" • xGI/90 = attacking rate • CS odds = clean-sheet probability • Model estimates, not guaranteed",76,muted)
    approved_social_footer(canvas)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    info=PngInfo();info.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,format="PNG",compress_level=6,pnginfo=info)
    return path
