from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from PIL import Image
import pytest

from vortex import (afternoon_rotation_render, autonomous_render, availability_board,
                    availability_render, odds_board, odds_board_render)
from vortex.afternoon_rotation import build_rotation
from vortex.autonomous_schedule import AFTERNOON, catchup_slots, publication_key
from vortex.queue_retry import verified_caption
from test_autonomous_engine import world  # noqa: F401

MONDAY = datetime(2026, 11, 16, 13, 30, tzinfo=ZoneInfo('America/New_York'))


def test_monday_is_retired_and_tuesday_still_deduplicates_across_gw_change():
    assert AFTERNOON not in catchup_slots(MONDAY, {}, 11, limit=None)
    tuesday = MONDAY + timedelta(days=1)
    assert AFTERNOON not in catchup_slots(tuesday-timedelta(seconds=1), {}, 11, limit=None)
    assert AFTERNOON in catchup_slots(tuesday, {}, 11, limit=None)
    key = publication_key(AFTERNOON, tuesday, 11, '2026-27')
    assert key == publication_key(AFTERNOON, tuesday+timedelta(hours=1), 12, '2026-27')
    assert AFTERNOON not in catchup_slots(tuesday, {key: {'status': 'delivered'}}, 12, limit=None)


@pytest.mark.parametrize('day,kind', [
    (2, 'low_owned_six'), (3, 'odds_board'),
    (4, 'rotation_value'), (5, 'rotation_transfers'), (6, 'odds_board'), (7, 'rotation_transfers'),
])
def test_all_editions_render_one_png_with_five_caption_lines(day, kind, world, tmp_path, monkeypatch):
    snapshot, _, evidence, model = world
    monkeypatch.setenv('FPL_TELEGRAM_HANDLE', '@FPLVortexDailyBot')
    monkeypatch.setenv('FPL_DISCORD_HANDLE', '@fplvortex')
    monkeypatch.setattr(availability_board, 'fetch_verified_xpts', lambda *a, **kw: {})
    for renderer in (autonomous_render, availability_render, afternoon_rotation_render):
        monkeypatch.setattr(renderer, '_assets', lambda *a, **kw: (
            Image.new('RGBA', (80, 90), '#627FC0'), Image.new('RGBA', (40, 40), '#40DCD8')))
    monkeypatch.setattr(odds_board_render, '_media', lambda *a: Image.new('RGBA', (40, 40), '#40DCD8'))
    # Simulate more than ten fixtures to exercise the single-image double-GW layouts.
    if day in (3, 6):
        source = snapshot.fixtures[0]
        snapshot.fixtures.extend({**source, 'id': 901 + i} for i in range(9))
    mk = {'home_goals': 1.8, 'away_goals': 1.0, 'home_cs': 36, 'away_cs': 17,
          'home_win_market_pct': 53, 'away_win_market_pct': 20}
    monkeypatch.setattr(odds_board, 'verified_match_odds',
                        lambda snap, fixtures, **kw: {f['id']: mk for f in fixtures})
    now = MONDAY + timedelta(days=day-1)
    plan = build_rotation(AFTERNOON, snapshot, now, evidence, model)
    assert plan.edition == AFTERNOON.edition and plan.kind == kind
    assert plan.extra['rotation_day'] == day
    assert plan.extra.get('market_outlook', False) == (day == 3)
    assert len([l for l in verified_caption(plan.title, plan.caption).splitlines() if l]) == 5
    assert len(plan.caption.splitlines()[-1].split()) == 4
    if day == 4:
        assert len(plan.players) == 17
    image_path = tmp_path / f'day-{day}.png'
    assert autonomous_render.render(plan, snapshot, now, image_path, evidence.session) == [image_path]
    with Image.open(image_path) as image:
        assert image.size == ((1080, 1920) if day in (3, 6) else (1920, 1080))
        image.verify()


def test_wednesday_market_outlook_uses_verified_solio_without_inventing_win_odds(
        world, tmp_path, monkeypatch):
    snapshot, _, evidence, model = world
    monkeypatch.setenv('FPL_TELEGRAM_HANDLE', '@FPLVortexDailyBot')
    monkeypatch.setenv('FPL_DISCORD_HANDLE', '@fplvortex')
    monkeypatch.setattr(odds_board_render, '_media', lambda *a: None)
    monkeypatch.setattr(odds_board, 'verified_match_odds', lambda *a, **kw: {})
    solio = dict(home_goals=1.8, away_goals=1.0, home_cs=36, away_cs=17)
    monkeypatch.setattr(odds_board, 'solio_match_projections',
                        lambda snap, fixtures, **kw: {f['id']: solio for f in fixtures})
    now = MONDAY + timedelta(days=2)
    plan = build_rotation(AFTERNOON, snapshot, now, evidence, model)
    assert plan.extra['market_outlook']
    assert plan.extra['solio_count'] == plan.extra['fixture_count']
    assert all(r['win'] is not None and r['win_source'] == 'S' and r['source'] == 'solio' for r in plan.extra['rows'])
    assert 'S: Solio' in plan.caption
    assert len([l for l in verified_caption(plan.title, plan.caption).splitlines() if l]) == 5
    assert plan.extra['sources'] == [odds_board.SOLIO_URL]
    output = tmp_path / 'solio-market-outlook.png'
    assert autonomous_render.render(plan, snapshot, now, output, evidence.session) == [output]
    with Image.open(output) as image:
        assert image.size == (1080, 1920)
        image.verify()

    monkeypatch.setattr(odds_board, 'solio_match_projections', lambda *a, **kw: {})
    monkeypatch.setattr(odds_board, 'recover', lambda *a, **kw: {})
    plan = build_rotation(AFTERNOON, snapshot, now, evidence, model)
    assert plan.extra['covered'] == 0
    assert all(r['goals'] is None and r['win'] is None for r in plan.extra['rows'])
    image_path = tmp_path / 'all-sources-unavailable.png'
    assert autonomous_render.render(plan, snapshot, now, image_path, evidence.session) == [image_path]
    with Image.open(image_path) as image:
        assert image.size == (1080, 1920)
        image.verify()
