"""#18: a weekly midfield role map, from verified completed-match events."""
from itertools import groupby
from pathlib import Path
from math import isfinite

import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .autonomous_schedule import season_id
from .graphic_numbers import updated_label

NUMBER = updated_label("thu-ball-box")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .editorial_inputs import RequiredInput
from .fpl import latest_completed_gw
from .matchup import _media
from .mini_league_graphic import _font, _official_portrait
from .weekly_analysis import common_row, player_totals

FIELDS = ('tackles_won', 'interceptions', 'recoveries', 'touches_opposition_box')
TITLE = 'Ball Winning vs Box Involvement'


def _rank(snapshot, players):
    rows = []
    for p, stats in players:
        if p['element_type'] != 3 or stats['minutes'] < 220:
            continue
        if stats.get('incomplete_metrics') or any(not isfinite(stats[k]) or stats[k]<0 for k in FIELDS):
            raise RequiredInput('Missing or invalid midfielder role data; hold rather than publish a proxy')
        row = common_row(snapshot, p, stats, 0, '')
        rows.append({k:row[k] for k in ('name','code','photo','minutes')} | {
            'id':p['id'], 'wins':sum(stats[k] for k in FIELDS[:3])*90/stats['minutes'],
            'box':stats[FIELDS[3]]*90/stats['minutes']})
    if len(rows) < 2:
        raise RequiredInput('Not enough qualifying midfielders for a percentile comparison')
    for key, axis in [('wins','x'),('box','y')]:
        rank = 0
        for _, group in groupby(sorted(rows,key=lambda r:r[key]),key=lambda r:r[key]):
            tied = list(group)
            for row in tied:
                row[axis] = (rank+(len(tied)-1)/2)*100/(len(rows)-1)
            rank += len(tied)
    return sorted(rows, key=lambda r:(-(r['x']+r['y']),r['name'],r['id']))


def build(snapshot, now):
    through = latest_completed_gw(snapshot)
    if not through:
        raise RequiredInput('No completed gameweek to compare')
    season = season_id(snapshot,now)
    with requests.Session() as client:
        players, _ = player_totals(snapshot, through, client, int(season.split('-')[0]), FIELDS,
                                   required_nonblank_by_position={3:FIELDS})
    rows = _rank(snapshot,players)
    return {'title':TITLE, 'facts':{'through':through,'season':season,'rows':rows},
            'caption':(f"Who wins the ball and still gets into the box? Through GW{through}, "
                       f"{rows[0]['name']} tops the combined ranking among {len(rows)} qualifying midfielders. "
                       "Follow FPL VORTEX on X for the next midfield shortlist. #FPL #FantasyPL #PremierLeague")}


def render(board, snapshot, path, *, session=None):
    verify_exact_master()
    with Image.open(MASTER) as src:
        src = src.convert('RGB')
        w,h = src.size
        # Preserve the aspect ratio of both baked-in corner logos, not a stretched landscape header.
        canvas = src.crop((0, int(.20*h), w, int(.92*h))).resize((4320,7680),Image.Resampling.LANCZOS)
        head = src.resize((4320,round(h*4320/w)),Image.Resampling.LANCZOS)
        canvas.paste(head.crop((0,0,4320,365)),(0,0))
    d=ImageDraw.Draw(canvas)
    white,muted,gold,cyan='#F5F9FF','#BAD0DF','#FFCF72','#74EAEC'
    def txt(x,y,s,size,color=white,anchor='lm',maxw=4020):
        while size>28 and d.textlength(str(s),font=_font(size))>maxw:
            size-=3
        d.text((x,y),str(s),font=_font(size),fill=color,anchor=anchor)
    f=board['facts']; rows=f['rows']; L,R,T,B=400,3930,1160,4610
    d.rounded_rectangle((150,410,4170,7350),80,fill='#10213D',outline='#47708C',width=9)
    txt(2160,575,'BALL WINNING vs BOX INVOLVEMENT',210,anchor='mm',maxw=3750)
    txt(2160,805,f"{NUMBER}  •  THROUGH GW{f['through']}  •  {len(rows)} MIDFIELDERS  •  220+ MINUTES",113,cyan,'mm')
    txt(L,1020,'OPPOSITION BOX TOUCHES PERCENTILE',96,gold)
    d.rectangle((L,T,R,B),fill='#1A2F4D')
    d.rectangle(((L+R)//2,T,R,(T+B)//2),fill='#164449')
    for i in range(0,101,20):
        x=L+(R-L)*i/100; y=B-(B-T)*i/100
        d.line((x,T,x,B),fill='#56748D',width=6);d.line((L,y,R,y),fill='#56748D',width=6)
        txt(x,B+75,i,85,muted,'mm');txt(L-34,y,i,85,muted,'rm')
    txt(2160,4850,'BALL WINNING PERCENTILE',110,cyan,'mm')
    loc=lambda r:(round(L+(R-L)*r['x']/100),round(B-(B-T)*r['y']/100))
    for r in rows:
        x,y=loc(r);d.ellipse((x-15,y-15,x+15,y+15),fill=muted)
    labels=[]
    for idx,r in enumerate(rows[:8],1):
        x,y=loc(r)
        # Deconflict numbers; the leader line always points at the real value.
        for dy in [0]+[sign*i*115 for i in range(1,10) for sign in (1,-1)]:
            py=max(T+55,min(B-55,y+dy));px=max(L+56,min(R-56,x))
            if all((px-a)**2+(py-b)**2>=110**2 for a,b in labels):break
        labels.append((px,py))
        d.line((x,y,px,py),fill=gold,width=6)
        d.ellipse((px-53,py-53,px+53,py+53),fill='#122840',outline=gold,width=7)
        txt(px,py,idx,78,gold,'mm')
    txt(260,5075,'THE SHORTLIST',128)
    txt(4015,5075,'BALL WINS / BOX TOUCHES PER 90',82,cyan,'rm')
    def legend(client):
        cache={}
        for j,r in enumerate(rows[:8]):
            x=245+j%2*1935;y=5240+j//2*380
            d.rounded_rectangle((x,y,x+1850,y+345),38,fill='#203B56')
            portrait=_official_portrait(client,r['photo'])
            crest=_media(client,r['code'],'crest',cache)
            if portrait is None or crest is None:raise RequiredInput('Official player image or crest unavailable')
            contain(canvas,portrait,(x+12,y+15,300,315),crop_alpha=True)
            contain(canvas,crest,(x+300,y+38,105,105),crop_alpha=True)
            txt(x+430,y+97,f"{j+1}. {r['name']}",126,maxw=1360)
            txt(x+330,y+238,f"{r['wins']:.1f} wins   /   {r['box']:.1f} touches",94,cyan,maxw=1460)
    if session is None:
        with requests.Session() as client:legend(client)
    else:legend(session)
    txt(2160,6900,'BALL WINS = TACKLES WON + INTERCEPTIONS + RECOVERIES',100,muted,'mm',3700)
    txt(2160,7120,'FPL CORE  •  PER-90 RATES  •  RANKED BY MEAN OF BOTH PERCENTILES',91,gold,'mm',3740)
    approved_social_footer(canvas)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo();meta.add_text('vortex_graphic_number',NUMBER)
    canvas.quantize(256,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).save(path,'PNG',optimize=True,pnginfo=meta)
    if path.stat().st_size>8_000_000:raise ValueError('Graphic exceeds original image delivery limit')
    return path
