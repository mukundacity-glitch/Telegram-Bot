import json
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

import hub_inputs as hub


class HubInputsTests(TestCase):
    def setUp(self):
        self.boot = {"events":[dict(id=1, deadline_time="2026-08-01T10:00:00Z", finished=True),
                               dict(id=2, deadline_time="2026-08-08T10:00:00Z", is_next=True)],
                     "elements":[dict(id=7,code=100,team=1)]}
        self.now = datetime(2026,8,7,18,tzinfo=timezone.utc)
        self.fx = [dict(id=3,event=2,team_h=1,team_a=2,kickoff_time="2026-08-08T12:00:00Z")]
        self.view = dict(version=1,status="provisional",settled=[1],
            receipt=dict(season="2026-27",start_gameweek=2,calculated_at="2026-08-07T17:00:00Z",
                         selected_math=dict(player_forecast=hub.MODEL),target_deadline="2026-08-08T10:00:00Z",
                         source_sha256={"event/1/live/":"a"*64}),
            players=[dict(player_id=7,player_code=100,team_id=1,gameweek=2,coverage="complete",
                          expected_minutes=60,analytical_xpts=3,expected_goals=.1)],
            fixtures=[dict(fixture_id=3,gameweek=2,home_team_id=1,away_team_id=2,
                           kickoff_time=self.fx[0]["kickoff_time"],home_clean_sheet_probability=.2,
                           away_clean_sheet_probability=.3,model_lambda_home=1,model_lambda_away=1)])

    def read(self):
        with patch.object(hub,"get",return_value=json.dumps(self.view).encode()):
            return hub.planning(self.boot,self.fx,now=self.now)

    def test_without_decisions(self):
        self.assertEqual(self.read(),self.view)

    def test_leakage(self):
        self.view["settled"].append(2)
        with self.assertRaises(ValueError):
            self.read()

    def test_fixture_change(self):
        self.fx[0]["team_a"]=4
        with self.assertRaises(ValueError):
            self.read()

    def test_stale(self):
        self.view["receipt"]["calculated_at"]="2026-08-06T17:00:00Z"
        with self.assertRaises(ValueError):
            self.read()
