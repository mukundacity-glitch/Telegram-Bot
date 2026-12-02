from datetime import datetime, timedelta
from vortex.autonomous_schedule import ET
from vortex.legacy_research_gap import WINDOWS, proof_valid

def test_existing_weekly_editions_require_advance_research_at_actual_post():
    for edition, (day, rh, rm, ph, pm) in WINDOWS.items():
        at = datetime(2026, 11, 30, ph, pm, tzinfo=ET) + timedelta(days=day)
        checked = at.replace(hour=rh, minute=rm)
        proof = {"date": at.date().isoformat(), "season": "2026-27", "gw": 12,
                 "checked_at": checked.isoformat()}
        assert proof_valid(edition, proof, "2026-27", 12, at)
        assert not proof_valid(edition, proof, "2026-27", 13, at)
        assert not proof_valid(edition, proof, "2026-27", 12, at-timedelta(minutes=1))
        proof["checked_at"] = (at-timedelta(minutes=179)).isoformat()
        assert not proof_valid(edition, proof, "2026-27", 12, at)


def test_delayed_research_still_requires_three_hours():
    from vortex.legacy_research_gap import research_due
    for edition, (day, rh, rm, ph, pm) in WINDOWS.items():
        nominal = datetime(2026,11,30,ph,pm,tzinfo=ET)+timedelta(days=day)
        start = nominal.replace(hour=rh,minute=rm)
        cutoff = nominal-timedelta(hours=3)
        assert not research_due(edition,start-timedelta(seconds=1))
        assert research_due(edition,start+timedelta(minutes=30))
        assert research_due(edition,cutoff)
        assert not research_due(edition,cutoff+timedelta(seconds=1))
        proof = {"date":nominal.date().isoformat(),"season":"2026-27","gw":14,
                 "checked_at":cutoff.isoformat()}
        assert proof_valid(edition,proof,"2026-27",14,nominal)
        proof["checked_at"]=(cutoff+timedelta(seconds=1)).isoformat()
        assert not proof_valid(edition,proof,"2026-27",14,nominal+timedelta(hours=1))


def test_catchup_does_not_displace_imminent_publication():
    from vortex.scheduled_dispatch import weekly_catchup_safe
    now = datetime(2026,12,1,9,tzinfo=ET)
    report = {"queue_enumerated":True,"status":"published",
              "next_due":{"trigger":(now+timedelta(minutes=45)).isoformat()}}
    assert weekly_catchup_safe(report,now)
    assert not weekly_catchup_safe({**report,"next_due":{"trigger":(now+timedelta(minutes=10)).isoformat()}},now)
    assert not weekly_catchup_safe({**report,"posts_retry_pending":1},now)
    assert not weekly_catchup_safe({"status":"research-verified"},now)
    assert weekly_catchup_safe({"status":"deferred-telegram-spacing","next_telegram_at":(now+timedelta(minutes=40)).isoformat()},now)
