from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
from vortex.daily_price_publisher import prepare,publish,window
from vortex.daily_price_data import observation,confirmed_preview
from vortex.syndication import save_journal,publish_shared

D=datetime.fromisoformat("2026-12-08T00:00:00+00:00")
W=D-timedelta(hours=1)
M=timedelta(minutes=1)


def snapshot(at,deadline=D,a=45,b=60):
    return SimpleNamespace(fetched_at=at,gameweek=lambda:15,team_code=lambda p:1,photo_code=lambda p:p["code"],
       players=[dict(id=i,code=i+300,now_cost=v,web_name=f"P{i}",element_type=1,
         can_transact=True,price_change_calibrating=False,price_change_percent=sign*80,
         price_change_projections=[{"offset":0,"projected_percent":sign*106,"likelihood":sign*4}])
          for i,v,sign in ((1,a,1),(2,b,-1))],game_config={"settings":{"price_change_deadlines":[deadline.isoformat()]},
       "status":{"price_change_last_updated":at.isoformat()}})


def render(p,s,path):
    Image.new("1",(7680,4320)).save(path,"PNG")


def test_retired_warning_cannot_prepare_or_publish(tmp_path):
    def never(*args, **kwargs):
        raise AssertionError("Retired edition must not render or send")
    for at in (W-10*M, W, W+M):
        s=snapshot(at)
        assert prepare("warning",s,at,root=tmp_path,renderer=never)["status"] == "skipped"
        assert publish("warning",s,at,root=tmp_path,clock=lambda:at,
                       sender=never,renderer=never)["status"] == "skipped"


def test_two_platform_receipts_and_immutable_retry(tmp_path):
    t=D+timedelta(hours=10)
    upcoming=D+timedelta(days=1)
    s=snapshot(t,upcoming,46,59)
    before=observation(snapshot(W),W,"26/27")
    after_at=D+20*M
    after=observation(snapshot(after_at,upcoming,46,59),after_at,"26/27")
    save_journal(tmp_path/"state/daily_price_evidence.json",{"confirmed_preview":confirmed_preview(before,after)})
    class Tg:
        calls=0
        def send_shared_document(self,*args):
            self.calls+=1
            return 31
    class Dc:
        calls=0
        def send(self,post):
            self.calls+=1
            if self.calls==1:
                raise RuntimeError("stub rejected")
            return 32
    tg,dc=Tg(),Dc()
    def send(post,path,at):
        return publish_shared(post,path,tg,dc,now_iso=at.isoformat())
    args=dict(root=tmp_path,clock=lambda:t,sender=send,renderer=render)
    a=publish("confirmed",s,t,**args)
    assert a["status"]=="partial" and a["receipt"]["telegram_message_id"]=="31" or (a["status"]=="partial" and a["receipt"]["telegram_message_id"]==31)
    assert publish("confirmed",s,t,**args)["status"]=="sent"
    assert publish("confirmed",s,t,**args)["status"]=="already-sent"
    assert (tg.calls,dc.calls)==(1,2)
    next((tmp_path/"outbox/assets").glob("*.png")).write_bytes(b"broken")
    assert publish("confirmed",s,t,**args)["status"]=="skipped"


def test_confirmed_requires_matching_dated_evidence(tmp_path):
    t=D+timedelta(hours=10); upcoming=D+timedelta(days=1)
    s=snapshot(t,upcoming,46,59)
    assert prepare("confirmed",s,t,root=tmp_path)["status"]=="skipped"
    before=observation(snapshot(W),W,"26/27"); post=D+20*M
    after=observation(snapshot(post,upcoming,46,59),post,"26/27")
    p=confirmed_preview(before,after)
    save_journal(tmp_path/"state/daily_price_evidence.json",{"confirmed_preview":p})
    m=prepare("confirmed",s,t,root=tmp_path,renderer=render)["manifest"]
    assert m["caption"].startswith("FPL PRICE CHANGES | LAST 24H") and not "forecast" in m["caption"]
    assert m["payload"]["falls"][0]["to_tenths"]==59
    t+=timedelta(days=1); s=snapshot(t,upcoming+timedelta(days=1))
    assert prepare("confirmed",s,t,root=tmp_path,renderer=render)["status"]=="skipped"


def test_morning_clock_is_independent_of_stale_forecast_timestamp():
    from vortex.daily_price_publisher import window
    t = D+timedelta(hours=10)
    upcoming = D+timedelta(days=1)
    s = snapshot(t,upcoming)
    s.game_config["status"]["price_change_last_updated"]=(t-timedelta(hours=4)).isoformat()
    assert window("confirmed",s,t)==(upcoming,t)


def test_delayed_morning_sends_once_with_original_identity_and_fresh_evidence(tmp_path, monkeypatch):
    from vortex import fixture_dispatch

    monkeypatch.setattr(fixture_dispatch, "live_enabled", lambda _: True)
    due = D + timedelta(hours=12)
    delayed = due + 165*M
    deadline = D + timedelta(days=1)
    after_at = D + 20*M
    before = observation(snapshot(W), W, "26/27")
    after = observation(snapshot(after_at, deadline, 46, 59), after_at, "26/27")
    save_journal(tmp_path/"state/daily_price_evidence.json", {"confirmed_preview": confirmed_preview(before, after)})
    calls = []

    def send(post, path, at):
        calls.append(post.identity)
        receipt = {"delivered": True, "discord_delivered": True,
                   "telegram_message_id": 41, "discord_message_id": 42}
        save_journal(path, {post.identity: receipt})
        return receipt

    args = dict(root=tmp_path, clock=lambda: delayed, sender=send, renderer=render)
    assert publish("confirmed", snapshot(delayed, deadline, 46, 59), delayed, **args)["status"] == "sent"
    assert publish("confirmed", snapshot(delayed, deadline, 46, 59), delayed, **args)["status"] == "already-sent"
    assert calls == ["daily-price-confirmed-20261208T1200Z"]
    expired = due + 180*M
    assert publish("confirmed", snapshot(expired, deadline, 46, 59), expired, **args)["status"] == "skipped"
    assert len(calls) == 1


def test_price_caption_is_copy_ready_and_only_counts_current_moves():
    from vortex.daily_price_publisher import _caption, _telegram_copy
    from vortex.telegram_copy import character_count
    p = {"rises":[{"name":"Gibbs-White","to_tenths":80}],
         "falls":[{"name":"Barkley","to_tenths":48}]*7,
         "older_rises":[{"name":"Old","to_tenths":50}]*7}
    caption = _caption("confirmed",p)
    assert caption == _telegram_copy("confirmed",p)
    assert "1 rise, 7 falls confirmed" in caption
    assert "Gibbs-White rises to £8.0m" in caption
    assert "transfer budget" in caption
    assert "Old" not in caption and "https://" not in caption and "11/32" not in caption
    assert caption.count("#") == 3 and character_count(caption) <= 280
    assert caption.endswith("#FPL #FPLPriceChanges #FantasyPremierLeague")


def test_warning_copy_distinguishes_threshold_progress_from_probability():
    from vortex.daily_price_publisher import _caption
    p = {"rises":[{"name":"P1","price_tenths":50}],
         "falls":[{"name":"P2","price_tenths":60}]}
    caption = _caption("warning",p)
    assert "could rise" in caption and "could fall" in caption
    assert "threshold progress is not probability" in caption
    assert caption.count("#") == 3
