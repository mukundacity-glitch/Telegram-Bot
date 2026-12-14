from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from vortex import sunday_fdr as fdr
from vortex.graphic_numbers import updated_label
from vortex.publishing_window import ZONE


def test_caption_uses_active_gameweek_span_and_three_tags():
    assert fdr.number() == updated_label("elite")
    assert "GW15–22" in fdr.caption([15, 22])
    assert fdr._valid_caption(fdr.caption([15]))
    assert not fdr._valid_caption(fdr.caption([15]) + " #another")
    with pytest.raises(ValueError, match="No active"):
        fdr.caption([])


def test_available_only_sunday_from_six(monkeypatch):
    monkeypatch.setattr("vortex.bot.read_state", lambda _: {})
    assert not fdr.needs_runtime(datetime(2026, 12, 14, 14, 59, tzinfo=ZONE))
    assert fdr.needs_runtime(datetime(2026, 12, 14, 15, tzinfo=ZONE))
    assert not fdr.needs_runtime(datetime(2026, 12, 13, 15, tzinfo=ZONE))


def test_partial_does_not_need_to_render_a_different_photo(tmp_path: Path):
    path = tmp_path / "calendar.png"
    with Image.new("RGB", fdr.SIZE, "navy") as image:
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("vortex_caption", fdr.caption([15]))
        metadata.add_text("vortex_graphic_number", fdr.number())
        image.save(path, pnginfo=metadata)
    assert fdr.caption_from_png(path) == fdr.caption([15])
    with Image.new("RGB", (360, 540), "navy") as replaced:
        replaced.save(path)
    with pytest.raises(ValueError, match="Invalid"):
        fdr.caption_from_png(path)


def test_live_runtime_preflight_matches_early_dispatch(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from vortex import bot, fpl, fixture_dispatch, queue_retry, telegram_spacing
    now = datetime(2026, 12, 14, 7, 51, tzinfo=ZONE)
    source = SimpleNamespace(fetched_at=now)
    monkeypatch.setenv("FPL_FIXTURE_LIVE", "true")
    monkeypatch.setattr(bot, "STATE", tmp_path)
    monkeypatch.setattr(bot, "read_state", lambda _: {})
    monkeypatch.setattr(fpl, "collect_snapshot", lambda: source)
    monkeypatch.setattr(queue_retry, "retry_source", lambda collect: collect())
    monkeypatch.setattr(telegram_spacing, "blocked_until", lambda _: None)
    def choose(snapshot, at, state, *, checks, advance=False):
        assert snapshot is source and at == now
        return ((0, now, 1, "elite", now), [], None) if advance else (None, [], None)
    monkeypatch.setattr(fixture_dispatch, "select", choose)
    assert fdr.needs_runtime(now)


def test_only_post_one_filters_expired_gameweek_and_preserves_cup_cards():
    from copy import deepcopy
    from datetime import timezone
    from vortex.fdr_reference import render, views
    from vortex.fdr_reference.config import load

    at = datetime(2026,12,14,15,tzinfo=timezone.utc)
    config = load()["presentation"]
    payload = {
        "teams":[{"id":1,"name":"Arsenal","short_name":"ARS"}],
        "events":[
            {"id":16,"finished":False,"deadline_time":"2026-12-12T11:00:00Z"},
            {"id":17,"finished":False,"deadline_time":"2026-12-26T11:00:00Z"},
            {"id":18,"finished":False,"deadline_time":"2026-12-29T18:00:00Z"},
        ],
        "gameweeks":[16,17,18],
        "season":"2026-27","model_version":"test",
        "as_of_utc":at.isoformat(),
        "rows":[
            {"team_id":1,"gameweek":16,"kickoff":"2026-12-12T15:00:00Z","finished":True,
             "opponent":"OLD","venue":"H","overall_fdr":5.0,"projected_goals":0.5,"cs_probability":0.1},
            {"team_id":1,"gameweek":16,"kickoff":None,"finished":False,
             "opponent":"PASTTBD","venue":"A","overall_fdr":4.0,"projected_goals":0.6,"cs_probability":0.2},
            {"team_id":1,"gameweek":17,"kickoff":"2026-12-26T15:00:00Z","finished":False,
             "opponent":"NEW","venue":"A","overall_fdr":2.0,"projected_goals":1.5,"cs_probability":0.4,
             "rest_days":3.5},
            {"team_id":1,"gameweek":18,"kickoff":"2026-12-29T20:00:00Z","finished":False,
             "opponent":"FUT","venue":"H","overall_fdr":3.0,"projected_goals":1.2,"cs_probability":0.3},
        ],
        "supplemental_schedule":{"events":[
            {"type":"EUROPE","competition_code":"UCL","opponent":"PSG","venue":"H",
             "team_codes":["ARS"],"start_utc":"2026-12-09T20:00:00Z","source":"fixture"},
            {"type":"LEAGUE_CUP","opponent":"CHE","venue":"A",
             "team_codes":["ARS"],"start_utc":"2026-12-16T20:00:00Z","source":"fixture"},
        ]},
    }
    original = deepcopy(payload)
    weeks = views.definitions(payload,config)[2]["weeks"]
    assert weeks == [16,17,18]  # shared planning view is unchanged
    future = fdr._upcoming_weeks(payload,weeks,at)
    assert future == [17,18]
    assert fdr._upcoming_weeks(payload,weeks,datetime(2026,12,12,11,tzinfo=timezone.utc)) == future
    assert fdr._upcoming_weeks(payload,weeks,datetime(2026,12,12,10,59,tzinfo=timezone.utc)) == weeks
    assets = {"badges":{}}
    before = render.calendar_table(payload,weeks,assets,config,"calendar","overall")
    after = render.page(payload,future,assets,config,kind="calendar",capture=True,
                        calendar_weeks=weeks,edition="1/32")
    assert "GW16" in before and "OLD[H]" in before and "PASTTBD" in before
    assert "GW16" not in after and "OLD[H]" not in after and "PASTTBD" not in after
    for value in ("GW17","GW18","NEW[A]","FUT[H]","3.5d","PSG[H]","CHE[A]"):
        assert value in before and value in after
    assert 'data-fdr="2.5"' in after
    assert fdr.caption(future).startswith("1/32") and "GW17–18" in fdr.caption(future)
    assert payload == original
    assert render.calendar_table(payload,weeks,assets,config,"calendar","overall") == before
