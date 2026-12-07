"""Offline source, ranking, and caption checks for the combined Sunday edition."""
from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import unittest

from vortex.editorial_inputs import RequiredInput
from vortex.fpl import FplSnapshot
from vortex.sunday_position_data import build_sunday_position_watch

NOW = datetime(2026, 12, 6, 13, tzinfo=timezone.utc)
TARGET = 15


def fixture(gw, *, home=1, away=2, identifier=None, offset=None, finished=None):
    if finished is None:
        finished = gw < 14
    return {
        "id": identifier or gw, "event": gw, "team_h": home, "team_a": away,
        "finished": finished, "started": finished,
        "kickoff_time": (NOW + timedelta(days=offset if offset is not None else gw - 14)).isoformat(),
        "team_h_difficulty": 2, "team_a_difficulty": 4,
    }


def player(pid, pos, **fields):
    return {
        "id": pid, "code": 1000 + pid, "element_type": pos, "web_name": f"Player {pid}",
        "team": 1, "status": "a", "minutes": 700, "now_cost": 62,
        "form": "5.4", "selected_by_percent": "12.2", "points_per_game": "4.8", "ep_next": "5.0",
        **fields,
    }


def history(gws=(11, 12, 13, 14), **fields):
    return [
        {
            "round": gw, "fixture": gw, "was_home": True, "opponent_team": 2,
            "minutes": 80, "total_points": 4, "expected_goal_involvements": "0.45",
            "clean_sheets": 1, "saves": 3, **fields,
        }
        for gw in gws
    ]


def snapshot(players=None, fixtures=None):
    return FplSnapshot(
        players if players is not None else [player(pos * 10 + index, pos)
                                            for pos in range(1, 5) for index in range(6)],
        {1: {"short_name": "AAA", "code": 101}, 2: {"short_name": "BBB", "code": 102},
         3: {"short_name": "CCC", "code": 103}},
        [{"id": gw, "finished": gw < 14, "is_current": gw == 14, "is_next": gw == TARGET,
          "deadline_time": (NOW + timedelta(days=gw-14, hours=-4)).isoformat()}
         for gw in (11, 12, 13, 14, TARGET, 16)],
        fixtures if fixtures is not None else [fixture(gw) for gw in (11, 12, 13, 14, TARGET, 16)],
        NOW,
    )


class PositionWatchTests(unittest.TestCase):
    def build(self, s=None, histories=None, *, now=NOW):
        histories = histories or {}
        return build_sunday_position_watch(s or snapshot(), now, history_loader=lambda pid, _: histories.get(pid, history()))

    def test_all_four_positions_and_exact_next_gameweek_metrics(self):
        board = self.build()
        self.assertEqual((board.gw, board.through_gw, board.data_at), (15, 13, NOW))
        self.assertEqual([(s.position, len(s.players)) for s in board.sections],
                         [("MID", 4), ("DEF", 4), ("GK", 2), ("FWD", 3)])
        picks = [p for s in board.sections for p in s.players]
        self.assertEqual(len({p.player_id for p in picks}), 13)
        for section, value in zip(board.sections, (1.35, 3, 9, 1.35)):
            pick = section.players[0]
            self.assertEqual((pick.metric_value, pick.recent_minutes, pick.recent_points), (value, (80, 80, 80), 12))
            self.assertEqual((pick.form, pick.price, pick.ownership), (5.4, "£6.2m", 12.2))
            self.assertEqual([(m.opponent, m.venue, m.fdr, m.opponent_code) for m in pick.fixtures],
                             [("BBB", "H", 2, 102)])
        self.assertIn("GW15", board.caption)
        self.assertIn("through GW13", board.caption)
        self.assertNotIn("predicted points", board.caption)
        with self.assertRaises(FrozenInstanceError):
            board.gw = 16

    def test_highest_rank_is_stable_and_uses_recent_returns_not_only_form(self):
        s = snapshot()
        s.players[12]["form"] = "20.0"
        strong = history(total_points=10)
        strong[-1]["total_points"] = -9  # this is current GW14; ignored entirely
        a = self.build(s, {31: strong})
        b = self.build(replace(s, players=list(reversed(s.players))),
                       {31: list(reversed(strong))})
        self.assertEqual(a, b)
        self.assertEqual(a.sections[0].players[0].player_id, 31)
        self.assertEqual(a.sections[0].players[0].recent_points, 30)

    def test_rejects_unverified_metrics_broken_joins_and_low_minutes(self):
        s = snapshot()
        s.players.extend([player(99, 3, status="i", form=99), player(100, 3, team=3, form=99)])
        missing = history(expected_goal_involvements=None)
        wrong_opp = history(opponent_team=3)
        flagged = history(minutes=62)
        stale = history((11, 12, 14))
        with self.assertRaisesRegex(RequiredInput, "4 verified midfielders; found 2"):
            self.build(s, {30: missing, 31: wrong_opp, 32: flagged, 33: stale})

    def test_double_keeps_both_fixtures_in_time_order_with_venue_specific_fdr(self):
        s = snapshot()
        s.fixtures.insert(0, fixture(TARGET, home=3, away=1, identifier=150, offset=5, finished=False))
        pick = self.build(s).sections[0].players[0]
        self.assertEqual([(m.fixture_id, m.opponent, m.venue, m.fdr) for m in pick.fixtures],
                         [(15, "BBB", "H", 2), (150, "CCC", "A", 4)])
        s.fixtures[0]["team_a_difficulty"] = None
        with self.assertRaisesRegex(RequiredInput, "verified midfielders; found 0"):
            self.build(s)

    def test_finished_flag_cannot_hide_an_unfinished_assigned_match(self):
        s = snapshot()
        s.events[3]["finished"] = True
        self.assertEqual(self.build(s).through_gw, 13)

    def test_stale_snapshot_locked_deadline_and_missing_timestamps_fail(self):
        with self.assertRaisesRegex(RequiredInput, "freshly fetched"):
            self.build(now=NOW + timedelta(minutes=31))
        with self.assertRaisesRegex(RequiredInput, "future FPL deadline"):
            self.build(now=NOW + timedelta(minutes=10),
                       s=replace(snapshot(), events=[
                           {"id": TARGET, "deadline_time": (NOW + timedelta(minutes=1)).isoformat()}]))
        s = snapshot()
        s.events[4].pop("deadline_time")
        s.events[5].pop("deadline_time")
        with self.assertRaisesRegex(RequiredInput, "future FPL deadline"):
            self.build(s)

    def test_caption_escapes_telegram_markup_and_stays_under_caption_limit(self):
        s = snapshot()
        s.players[12]["web_name"] = "<Player & Co>"
        caption = self.build(s).caption
        self.assertIn("&lt;Player &amp; Co&gt;", caption)
        self.assertNotIn("<Player", caption)
        for p in s.players:
            p["web_name"] = "<" + ("very long name " * 90) + str(p["id"]) + ">"
        board = self.build(s)
        self.assertLess(len(board.caption.encode("utf-16-le")) // 2, 1024)
        self.assertIn("4 midfielders · 4 defenders · 2 keepers · 3 forwards", board.caption)


if __name__ == "__main__":
    unittest.main()
