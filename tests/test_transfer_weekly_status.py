from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from vortex import winter_transfers as desk
from vortex.fixture_schedule import cycle_start, eastern_at
from vortex.edition_audit import coverage

ET = ZoneInfo("America/New_York")
NOW = datetime(2026,12,19,12,tzinfo=ET)
SINCE = eastern_at(cycle_start(NOW),0)
def snap(at=NOW):
    return SimpleNamespace(fetched_at=at,teams={i:{} for i in range(20)},players=[{"id":1}],
                           events=[{"id":1,"deadline_time":"2026-08-15T10:00:00Z"}],gameweek=lambda:16)

def test_weekly_status_receipt_once(monkeypatch,tmp_path):
    monkeypatch.setenv("FPL_FIXTURE_LIVE","true")
    monkeypatch.delenv("FPL_FIXTURE_LIVE_START",raising=False)
    monkeypatch.setattr(desk,"safe_gap",lambda *_:True)
    monkeypatch.setattr(desk,"priority_gap",lambda *_:True)
    sent=[]
    def render(path,*_):
        path.write_bytes(b"status")
        return path
    monkeypatch.setattr("vortex.winter_transfer_graphic.render_status",render)
    def send(post,path,*_,now_iso):
        sent.append(post)
        r={"delivered":True,"discord_delivered":True,"telegram_message_id":1,"discord_message_id":2,
           "telegram_delivered_at":now_iso,"discord_delivered_at":now_iso}
        receipts=desk.load_journal(path);receipts[post.identity]=r;desk.save_journal(path,receipts)
        return r
    monkeypatch.setattr(desk,"publish_shared",send)
    src=lambda:({"details":{"selectedSeason":"2026/2027"}},desk.FOTMOB)
    def run(at):
        return desk.tick(snap(at),at,tmp_path,object,object,source=src,load_rows=lambda *_:{})
    assert run(NOW)["new_posts"]==1
    assert "No confirmed permanent or loan moves listed" in sent[0].caption
    assert coverage(tmp_path/"state",NOW)=={28}
    assert run(NOW+timedelta(minutes=60)) is None
    assert len(sent)==1

def test_failed_source_cannot_become_no_news(monkeypatch,tmp_path):
    monkeypatch.setattr(desk,"weekly_window",lambda *_:SINCE)
    monkeypatch.setattr(desk,"safe_gap",lambda *_:True)
    monkeypatch.setattr(desk,"priority_gap",lambda *_:True)
    def fail():
        raise ValueError("feed failed")
    def never(*a,**k):
        raise AssertionError("No false status publication")
    monkeypatch.setattr(desk,"publish_shared",never)
    assert desk.tick(snap(),NOW,tmp_path,object,object,source=fail) is None
    assert desk.load_journal(tmp_path/"state/transferdesk_confirmed.json")["_source"]["last_error"]=="ValueError"

def test_weekly_gate_respects_saturday_and_fresh_fpl(monkeypatch,tmp_path):
    monkeypatch.setenv("FPL_FIXTURE_LIVE","true")
    monkeypatch.delenv("FPL_FIXTURE_LIVE_START",raising=False)
    assert desk.weekly_window(snap(),NOW,tmp_path/"state")==SINCE
    earlier=NOW-timedelta(hours=3)
    assert desk.weekly_window(snap(earlier),earlier,tmp_path/"state") is None
    assert desk.weekly_window(snap(NOW-timedelta(minutes=21)),NOW,tmp_path/"state") is None

def test_status_does_not_publish_when_cooldown_blocks(monkeypatch,tmp_path):
    monkeypatch.setattr(desk,"weekly_window",lambda *_:SINCE)
    monkeypatch.setattr(desk,"safe_gap",lambda *_:False)
    src=lambda:({"details":{"selectedSeason":"2026/2027"}},desk.FOTMOB)
    assert desk.tick(snap(),NOW,tmp_path,object,object,source=src,load_rows=lambda *_:{}) is None
    assert not (tmp_path/"outbox/assets").exists()
