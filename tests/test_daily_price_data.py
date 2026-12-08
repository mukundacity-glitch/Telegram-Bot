import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from vortex.daily_price_data import confirmed_preview, forecast_preview, observation, RequiredInput


def snap(at, target, a=45, b=60):
    players = [dict(id=i,code=i+300,now_cost=v,web_name=f"P{i}",element_type=1,
                    can_transact=True,price_change_calibrating=False,price_change_percent=sign*80,
                    price_change_projections=[{"offset":0,"projected_percent":sign*106,"likelihood":sign*4}])
               for i,v,sign in ((1,a,1),(2,b,-1))]
    return SimpleNamespace(fetched_at=at,players=players,team_code=lambda p:1,photo_code=lambda p:p["code"],
        game_config={"settings":{"price_change_deadlines":[target.isoformat()]},
                     "status":{"price_change_last_updated":at.isoformat()}})


class DailyPrices(unittest.TestCase):
    def setUp(self):
        self.deadline = datetime.fromisoformat("2026-12-08T00:00:00+00:00")
        self.warn = self.deadline - timedelta(hours=1)
        self.s = snap(self.warn,self.deadline)

    def test_forecast(self):
        r = forecast_preview(self.s,self.warn)
        self.assertEqual(r["target_at"],self.warn.isoformat())
        self.assertEqual(r["rises"][0]["projected_threshold_progress_percent"],106)
        self.assertEqual(r["falls"][0]["likelihood_band"],-4)
        self.assertIsNone(forecast_preview(self.s,self.warn+timedelta(minutes=1)))

    def test_stale_and_no_forecast(self):
        with self.assertRaises(RequiredInput):
            forecast_preview(self.s,self.warn+timedelta(minutes=20))
        self.s.players.clear()
        self.assertIsNone(forecast_preview(self.s,self.warn))

    def test_dst_gap(self):
        target=datetime.fromisoformat("2027-03-16T00:00:00+00:00")
        warn=target-timedelta(hours=1)
        r=forecast_preview(snap(warn,target),warn)
        self.assertEqual(datetime.fromisoformat(r["target_at"]).astimezone(ZoneInfo("America/New_York")).hour,19)

    def test_settled_pair(self):
        later=self.deadline+timedelta(minutes=20)
        before=observation(self.s,self.warn,"26/27")
        after=observation(snap(later,self.deadline+timedelta(days=1),46,59),later,"26/27")
        r=confirmed_preview(before,after)
        self.assertEqual([x["to_tenths"] for x in r["rises"]],[46])
        self.assertEqual([x["to_tenths"] for x in r["falls"]],[59])
        self.assertIsNone(confirmed_preview(before,dict(after,season="27/28")))
        quiet = confirmed_preview(before,dict(after,players=before["players"]))
        self.assertEqual(quiet["rises"] + quiet["falls"], [])
        self.assertEqual(quiet["compared_players"], 2)
        self.assertIsNone(confirmed_preview(before,dict(after,players={"new":[67,"X"]})))
        self.assertIsNone(confirmed_preview(before,dict(after,at=(later+timedelta(hours=4)).isoformat())))

    def test_reject_duplicate_code(self):
        self.s.players[1]["code"]=self.s.players[0]["code"]
        with self.assertRaises(RequiredInput):
            observation(self.s,self.warn,"26/27")


def test_older_rows_fill_eight_without_inflating_latest_counts():
    from vortex.daily_price_data import with_recent_history, SOURCE
    cutoff = datetime.fromisoformat("2026-12-08T00:00:00+00:00")
    def row(code, old, new):
        return dict(code=code, name=f"P{code}", from_tenths=old, to_tenths=new)
    def edition(at, rises, falls, season="2026-27"):
        return dict(edition="daily-price-confirmed",source=SOURCE,season=season,
                    update_at=at.isoformat(),last_before=(at-timedelta(minutes=30)).isoformat(),
                    first_after=(at+timedelta(minutes=30)).isoformat(),compared_players=679,
                    rises=rises,falls=falls)
    current = edition(cutoff,[row(1,49,50)],[row(i,51,50) for i in range(11,18)])
    previous = edition(cutoff-timedelta(days=1),[row(i,49,50) for i in range(1,11)],
                       [row(18,51,50),row(19,51,50)])
    older = edition(cutoff-timedelta(days=2),[row(20,49,50)],[])
    future = edition(cutoff+timedelta(days=1),[row(21,49,50)],[])
    roster = [dict(code=i,web_name=f"P{i}",now_cost=50) for i in range(1,22)]
    result = with_recent_history(current,[older,previous,future,previous],roster)
    assert result["rises"] == current["rises"] and result["falls"] == current["falls"]
    assert len(result["older_rises"]) == 7 and len(result["older_falls"]) == 1
    assert all(r["observed_at"] == previous["update_at"] for r in result["older_rises"]+result["older_falls"])
    codes = [r["code"] for side in ("rises","falls","older_rises","older_falls") for r in result[side]]
    assert len(codes) == len(set(codes)) == 16
    assert with_recent_history(current,[],roster)["older_rises"] == []
