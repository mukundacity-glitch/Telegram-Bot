from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from vortex import odds_recovery as r

def test_calculated_probabilities_are_labelled_and_normalized():
    result = r.rates_model(1.6, 1.1, "Official FPL", "F")
    assert result["forecast_source"] == "F"
    assert abs(sum(result[k] for k in ("home_win_model_pct","draw_model_pct","away_win_model_pct"))-100)<.2
    assert "home_win_market_pct" not in result

def test_history_excludes_unfinished_and_future_matches():
    now=datetime(2026,12,16,tzinfo=timezone.utc)
    history=[dict(team_h=1,team_a=2,team_h_score=2,team_a_score=1,finished=True,
                  kickoff_time=(now-timedelta(days=i+1)).isoformat()) for i in range(20)]
    fixture=dict(id=100,team_h=1,team_a=2,kickoff_time=(now+timedelta(days=1)).isoformat())
    snap=SimpleNamespace(fetched_at=now,fixtures=history)
    expected=r.history_model(snap,[fixture])
    assert expected[100]["home_goals"] == 2
    snap.fixtures += [dict(history[0],team_h_score=15,finished=False),
                      dict(history[0],team_h_score=15,kickoff_time=fixture["kickoff_time"])]
    assert r.history_model(snap,[fixture]) == expected

def test_public_snapshot_matches_fixture_and_rejects_stale():
    from email.utils import format_datetime
    now=datetime(2026,12,16,12,tzinfo=timezone.utc)
    snapshot=SimpleNamespace(fetched_at=now,teams={1:{"name":"Arsenal"},2:{"name":"Chelsea"}})
    fixture=dict(id=3,team_h=1,team_a=2,kickoff_time="2026-12-19T15:00:00+00:00")
    body="Div,Date,Time,HomeTeam,AwayTeam,B365H,B365D,B365A,PSH,PSD,PSA\nE0,19/12/2026,15:00,Arsenal,Chelsea,2.1,3.4,3.7,2.1,3.4,3.7\n"
    class Session:
        def get(self,*a,**kw):
            return SimpleNamespace(headers={"Last-Modified":format_datetime(self.stamp)},text=body,raise_for_status=lambda:None)
    client=Session()
    client.stamp=now-timedelta(hours=1)
    assert r.public_quotes(snapshot,[fixture],client)[3]["forecast_source"] == "W"
    assert not r.public_quotes(snapshot,[dict(fixture,team_a=1)],client)
    client.stamp=now-timedelta(days=6)
    assert not r.public_quotes(snapshot,[fixture],client)
