from datetime import datetime, timezone
from dataclasses import replace

import pytest

from vortex.fpl import FplSnapshot
from vortex import thu_transfer_decisions as t


def fixture():
    now=datetime.now(timezone.utc)
    players=[dict(id=i,team=1,status='a',code=i,element_type=3,web_name=f'P{i}',now_cost=50+i,
                  selected_by_percent='20' if i>1 else '3',starts=i+3,minutes=90*(i+3),
                  ep_next=str(i/2)) for i in range(1,8)]
    teams={i:dict(id=i,short_name=f'C{i}',name=f'Club {i}',code=i) for i in [1,2]}
    fs=[dict(id=i,event=gw,kickoff_time='2026-12-11T12:00:00Z',team_h=1,team_a=2,
             team_h_difficulty=2,team_a_difficulty=3) for i,gw in enumerate((15,15,17,18,19),1)]
    return FplSnapshot(players,teams,[dict(id=g,is_next=g==15) for g in range(15,20)],fs,now)


def test_distinct_available_players_and_missing_model(monkeypatch):
    s=fixture()
    s.players[-1]['status']='i'
    monkeypatch.setattr(t,'fetch_verified_xpts',lambda *a:{})
    b=t.build(s,s.fetched_at); f=b['facts']; rows=f['rows']
    assert len({r['id'] for r in rows})==5 and all(r['id']!=7 for r in rows)
    assert rows[-1]['ownership']<10 and rows[-2]['cost']<=6.5
    assert not f['model'] and all(r['xpts1'] is r['xpts5'] is None for r in rows)
    assert all(len(r['weeks'][0])==2 and not r['weeks'][1] and r['avg']==2 for r in rows)
    assert rows[0]['action']=='BUY' and rows[2]['action']=='HOLD'
    assert b==t.build(s,s.fetched_at)
    with pytest.raises(ValueError):
        t.build(replace(s,events=[dict(id=15,is_next=False)]),s.fetched_at)


def test_full_and_partial_fixture_model(monkeypatch):
    s=fixture()
    model={(p['id'],f['id']):dict(gw=f['event'],xpts=2.5,model='v1')
           for p in s.players for f in s.fixtures}
    monkeypatch.setattr(t,'fetch_verified_xpts',lambda *a:model)
    rows=t.build(s,s.fetched_at)['facts']['rows']
    assert all(r['xpts1']==5 and r['xpts5']==12.5 for r in rows)
    del model[rows[0]['id'],s.fixtures[1]['id']]
    f=t.build(s,s.fetched_at)['facts']
    assert not f['model'] and all(r['xpts1'] is r['xpts5'] is None for r in f['rows'])


def test_unavailable_optional_feed_still_builds(monkeypatch):
    def unavailable(*args):
        raise t.requests.Timeout("optional feed timed out")
    monkeypatch.setattr(t,'fetch_verified_xpts',unavailable)
    s=fixture()
    assert not t.build(s,s.fetched_at)['facts']['model']
