from datetime import datetime, timedelta
from vortex.autonomous_schedule import ET, SLOTS, eligible_on, slot_start
from vortex.daily_cutover import slots, research_window
from vortex.schedule import legacy_slots
from vortex.unified_runner import rotation_due

def test_entire_fixed_week_has_sixty_minute_nominal_spacing_and_recovery_slot():
    for day in range(23,30):
        now=datetime(2026,11,day,12,tzinfo=ET)
        times=[(slot_start(s,now),s.edition) for s in (*SLOTS,*slots(now)) if eligible_on(s,now)]
        times += [(now.replace(hour=h,minute=m),name) for name,(h,m) in legacy_slots(now).items()]
        if now.weekday()==4:
            times.append((now.replace(hour=20,minute=0),'rotation-planner'))
        times.sort()
        clocks = [t for t,_ in times]
        assert len(clocks)==len(set(clocks))
        overlaps = [(earlier,later) for (a,earlier),(b,later) in zip(times,times[1:])
                    if b-a<timedelta(hours=1)]
        assert overlaps == ([('most-transferred-in','elite'), ('daily_stats','form-minutes-targets')] if now.weekday()==6 else [])
        assert now.replace(hour=10,minute=30) not in clocks

def test_research_recovery_windows_keep_real_cutoffs():
    from vortex.autonomous_schedule import radar_research_due, radar_post_due, fdr_phase
    from vortex.unified_runner import rotation_research_due
    now=datetime(2026,11,27,0,0,tzinfo=ET)
    transfer, desk=slots(now)
    assert research_window(transfer,now.replace(hour=0,minute=43))
    assert not research_window(transfer,now.replace(hour=1,minute=31))
    assert research_window(desk,now.replace(hour=1,minute=43))
    assert research_window(desk,now.replace(hour=4,minute=58))
    assert radar_research_due(now.replace(hour=2,minute=13))
    assert rotation_research_due(now.replace(hour=3,minute=13))
    assert radar_research_due(now.replace(hour=7,minute=43))
    assert not radar_research_due(now.replace(hour=8,minute=30))
    assert radar_post_due(now.replace(hour=11,minute=58))
    assert not radar_post_due(now.replace(hour=12,minute=0))
    assert rotation_research_due(now.replace(hour=16,minute=43))
    assert not rotation_research_due(now.replace(hour=17,minute=0))
    assert rotation_due(now.replace(hour=20,minute=28))
    saturday=now+timedelta(days=1)
    assert fdr_phase(saturday.replace(hour=3,minute=13))=='research'
    assert fdr_phase(saturday.replace(hour=15,minute=28))=='research'
    assert fdr_phase(saturday.replace(hour=17,minute=0)) is None
