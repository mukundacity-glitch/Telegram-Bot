from datetime import datetime, timezone

import pytest

from vortex import thu_injuries as mod
from vortex.fpl import FplSnapshot

def sample():
    ps=[dict(id=i,team=1,code=i+100,web_name=f'Player {i}',status=s,starts=9,
             selected_by_percent=str(50-i),news='Official note' if s!='a' else '')
        for i,s in enumerate(('i','s','d','u','a','a'),1)]
    past=[dict(id=i,team_h=1,team_a=2,finished=True,event=i,kickoff_time=f'2026-10-{i:02}T12:00:00Z') for i in (1,2,3,4)]
    upcoming=[dict(id=i,team_h=1,team_a=2,finished=False,event=w,team_h_difficulty=4,team_a_difficulty=2)
              for i,w in ((5,5),(6,5),(8,7))]
    return FplSnapshot(ps,{1:dict(short_name='ARS',code=3),2:dict(short_name='MCI',code=11)},
                       [dict(id=w,is_next=w==5) for w in range(1,8)],past+upcoming,datetime.now(timezone.utc))

def test_real_match_evidence_and_exact_gws(monkeypatch):
    s=sample()
    monkeypatch.setattr(FplSnapshot,'gameweek',lambda self:5)
    def history(pid,session):
        return [dict(fixture=i,starts=(0 if pid==5 and i==3 else 1),minutes=88) for i in (1,2,3,4)]
    monkeypatch.setattr(mod,'get_history',history)
    a=mod.build(s,None)
    assert [r['status'] for r in a['facts']['injuries']]==['Injured','Suspended']
    assert [r['id'] for r in a['facts']['doubts']]==[3]
    assert [r['id'] for r in a['facts']['available']]==[6]
    r=a['facts']['available'][0]
    assert r['minutes']==[88,88,88] and r['starts']==3
    assert [len(g) for g in r['fixtures']]==[2,0,1]
    assert a['facts']==mod.build(s,None)['facts']

def test_unknown_last_three_hold(monkeypatch):
    monkeypatch.setattr(FplSnapshot,'gameweek',lambda self:5)
    monkeypatch.setattr(mod,'get_history',lambda pid,session:[])
    with pytest.raises(ValueError,match='No verified'):
        mod.build(sample(),None)
