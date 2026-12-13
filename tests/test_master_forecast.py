import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from vortex.my_fpl_data.verify_forecast import validate


class ForecastEditionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        self.meta = dict(season="2026-27", start_gameweek=38, through_gameweek=38,
                         calculated_at=self.now.isoformat(),
                         target_deadline=(self.now+timedelta(days=1)).isoformat(),
                         provider_commit="a"*40, official_source_sha256={"bootstrap":"b"*64},
                         selected_math={"player":"incumbent"}, scope="fresh_draft_forecast_no_model_promotion")
        team = dict(fixture_id=1, gameweek=38, home_team_id=1, away_team_id=2,
                    home_win_probability=.4, draw_probability=.3, away_win_probability=.3)
        for side in ("home", "away"):
            team.update({f"attack_fdr_{side}":2, f"defence_fdr_{side}":4,
                         f"overall_fdr_{side}":3, f"{side}_clean_sheet_probability":.3,
                         f"model_lambda_{side}":1.4})
        self.doc = dict(metadata=self.meta, roster=[dict(player_id=1,team_id=1)],
                        decisions=dict(generic_wildcard_draft=dict(status="ready",
                        analysis_gameweeks=[38], independent_weekly_xi_checks=[{}]),
                        generic_free_hit_draft={"squad":[1]}, plans=[{}]),
                        tables={"player_fixture":[dict(player_id=1, fixture_id=1, gameweek=38,
                            expected_minutes=80, fixture_expected_points=5, analytical_xpts=5)],
                        "player_gameweek":[dict(player_id=1, gameweek=38, coverage="complete",
                            fixture_count=1, expected_minutes=80, analytical_xpts=5, gameweek_expected_points=5)],
                        "player_horizon":[{"player_id":1}], "team_fixture":[team]})

    def write(self):
        raw = json.dumps(self.doc).encode()
        r = {k:self.meta[k] for k in ("season","start_gameweek","through_gameweek",
             "calculated_at","target_deadline","provider_commit","selected_math")}
        r.update(schema_version=1, scope="verified_live_draft_no_consumer_activation",
                 source_sha256=self.meta["official_source_sha256"], forecast_sha256=hashlib.sha256(raw).hexdigest(),
                 rows={k:len(v) for k,v in self.doc["tables"].items()})
        (self.root/"current-predictions.json").write_bytes(raw)
        (self.root/"receipt.json").write_text(json.dumps(r))

    def check(self, **kw):
        return validate(self.root, now=self.now, **kw)

    def test_valid(self):
        self.write()
        self.assertEqual(self.check()["start_gameweek"], 38)

    def test_stale(self):
        self.meta["calculated_at"] = (self.now-timedelta(hours=13)).isoformat()
        self.write()
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.check()

    def test_wrong_target(self):
        self.write()
        with self.assertRaisesRegex(ValueError, "Wrong gameweek"):
            self.check(gameweek=37)

    def test_tamper(self):
        self.write()
        with (self.root/"current-predictions.json").open("ab") as f:
            f.write(b" ")
        with self.assertRaisesRegex(ValueError, "Checksum"):
            self.check()

    def test_duplicate(self):
        self.doc["tables"]["player_fixture"] *= 2
        self.write()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.check()

    def test_weekly_totals(self):
        self.doc["tables"]["player_gameweek"][0]["analytical_xpts"] = 4
        self.write()
        with self.assertRaisesRegex(ValueError, "totals disagree"):
            self.check()

    def test_pending_wildcard(self):
        self.doc["tables"]["player_gameweek"][0]["coverage"] = "pending"
        self.doc["decisions"]["generic_wildcard_draft"]["status"] = "blocked_pending_schedule"
        self.write()
        self.check()

    def test_wrong_fdr(self):
        self.doc["tables"]["team_fixture"][0]["overall_fdr_home"] = 4
        self.write()
        with self.assertRaisesRegex(ValueError, "totals disagree"):
            self.check()


def test_exact_points_or_no_replacement():
    from vortex.my_fpl_data import apply_points
    games = [[dict(gw=14,fixture_id=1), dict(gw=14,fixture_id=2), dict(gw=15,blank=True)]]
    edition = {"players":{"3":{"fixtures":[dict(fixture_id=1,xpts=5.23)]}}}
    assert apply_points(edition,[{"id":3}],games,[14,15]) is None
    assert "estimated_xpts" not in games[0][0]
    edition["players"]["3"]["fixtures"].append(dict(fixture_id=2,xpts=2.77))
    assert apply_points(edition,[{"id":3}],games,[14,15]) == [[8,0]]
    assert games[0][0]["estimated_xpts"] == 5.23


def test_align_rejects_rescheduled_fixture_or_team_change():
    from types import SimpleNamespace
    import pytest
    from vortex.my_fpl_data import align
    snap = SimpleNamespace(players=[dict(id=7, team=1)],
                           fixtures=[dict(id=40, event=20, team_h=1, team_a=2)])
    doc = dict(roster=[dict(player_id=7, team_id=1)], tables=dict(
        team_fixture=[dict(fixture_id=40, gameweek=20, home_team_id=1, away_team_id=2)],
        player_gameweek=[dict(gameweek=20, coverage="complete")],
        player_fixture=[dict(gameweek=20, fixture_id=40, player_id=7,
                             analytical_xpts=6.15, expected_minutes=81)]))
    assert align(doc,snap,[20])["players"]["7"]["fixtures"][0]["xpts"] == 6.15
    snap.players[0]["team"] = 2
    with pytest.raises(ValueError, match="Roster"):
        align(doc,snap,[20])
    snap.fixtures[0]["event"] = 21
    with pytest.raises(ValueError, match="Fixture"):
        align(doc,snap,[20])
