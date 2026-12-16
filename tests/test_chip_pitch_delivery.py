from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from vortex.chip_pitch_delivery import NATIVE_SIZE, publish
from vortex.graphic_numbers import updated_label
from vortex.schedule import TIMEZONE, resolve_slot
from vortex.syndication import load_journal


@pytest.mark.parametrize("key,hour,minute,number", [
    ("wildcard-pitch", 18, 45, "9/32"), ("free-hit-pitch", 21, 0, "10/32"),
])
def test_fixed_keys_and_monday_only(key, hour, minute, number):
    now = datetime(2026, 12, 7, hour, minute, tzinfo=TIMEZONE)
    assert updated_label(key) == number
    assert resolve_slot("auto", f"{minute} {hour} * * 1", now) == key
    for invalid in (now-timedelta(seconds=1), now+timedelta(days=1)):
        with pytest.raises(ValueError, match="Monday"):
            resolve_slot("auto", f"{minute} {hour} * * 1", invalid)
    with pytest.raises(ValueError, match="due queue only"):
        resolve_slot(key, None, now)


def test_wrong_gameweek_never_calls_any_transport(tmp_path):
    now = datetime(2026, 12, 7, 18, 45, tzinfo=TIMEZONE)
    with pytest.raises(ValueError, match="wrong chip or gameweek"):
        publish("wildcard-pitch", now, journal=tmp_path/"deliveries.json", assets=tmp_path/"art",
                telegram=object(), discord=object(), expected_gameweek=15,
                generator=lambda *a, **kw: ("never-used.png", {"gameweek": 14, "chip": "wildcard"}))
    assert not (tmp_path/"deliveries.json").exists()


def test_valid_original_pitch_is_stamped_in_metadata_only_and_delivered_once(tmp_path):
    now = datetime(2026, 12, 7, 21, tzinfo=TIMEZONE)
    calls = []
    def render(chip, temp, *, expected_gameweek):
        calls.append(("render", chip, expected_gameweek))
        path = temp/"pitch.png"
        Image.new("RGB", NATIVE_SIZE, "#365035").save(path)
        return path, {"gameweek": expected_gameweek, "chip": chip, "player_ids": list(range(1, 16))}

    def telegram(path, caption, title, gw):
        with Image.open(path) as check:
            assert check.size == NATIVE_SIZE and check.getpixel((0,0)) == (54,80,53)
            assert check.info["vortex_graphic_number"] == "10/32"
        assert caption.startswith("10/32") and gw == 15
        calls.append(("telegram", path.read_bytes()))
        return 901

    def discord(post):
        calls.append(("discord", post.image.read_bytes()))
        return "1001"

    led = tmp_path/"deliveries.json"
    args = dict(journal=led, assets=tmp_path/"art", expected_gameweek=15, generator=render,
                telegram=SimpleNamespace(send_shared_document=telegram), discord=SimpleNamespace(send=discord))
    assert publish("free-hit-pitch", now, **args) == 0
    assert publish("free-hit-pitch", now+timedelta(minutes=45), **args) == 0
    assert len(calls) == 3 and calls[1][1] == calls[2][1]
    row = load_journal(led)["2026-12-07:free-hit-pitch"]
    assert row["delivered"] and row["discord_delivered"]


def test_dst_and_price_warning_choose_the_correct_early_build(tmp_path):
    from vortex.chip_pitch_delivery import prep_key, prepared_for
    from vortex.syndication import save_journal
    monday = datetime(2026, 12, 7, 18, 45, tzinfo=TIMEZONE)
    assert prep_key(monday-timedelta(minutes=55)) == "wildcard-pitch"
    assert prep_key(monday-timedelta(minutes=55), price_enabled=True) == "wildcard-pitch"
    assert prep_key(monday.replace(hour=20, minute=5)) == "free-hit-pitch"
    assert not prep_key(monday+timedelta(days=1))
    assert not prepared_for("wildcard-pitch", monday, tmp_path)
    save_journal(tmp_path/"chip_pitch_prepared.json", {"2026-12-07:wildcard-pitch": {"gw": 15}})
    assert prepared_for("wildcard-pitch", monday, tmp_path)


def test_warmed_pitch_validates_real_official_facts_before_send():
    from vortex.chip_pitch_delivery import _verify_current_facts
    now = datetime(2026, 12, 7, 18, 45, tzinfo=TIMEZONE)
    later = now+timedelta(days=5)
    roster = [dict(id=p, code=p+100, team=(p%7)+1, now_cost=50, element_type=2,
                   status="a", chance_of_playing_next_round=None) for p in range(1,16)]
    report = {"gw": 15, "checked_deadline": later.isoformat(),
              "player_facts": {str(p["id"]):dict(p) for p in roster}}
    snapshot = SimpleNamespace(events=[{"id": 15, "deadline_time": later.isoformat()}],players=roster)
    _verify_current_facts(report,snapshot,now)
    roster[0]["status"]="i"
    with pytest.raises(ValueError,match="player facts changed"):
        _verify_current_facts(report,snapshot,now)


def test_live_chip_preparation_recovers_late_cron_and_preserves_receipts(tmp_path, monkeypatch):
    from vortex.chip_pitch_delivery import prep_key, needs_preparation
    from vortex.syndication import save_journal
    monkeypatch.setenv("FPL_FIXTURE_LIVE", "true")
    wednesday = datetime(2026, 12, 16, 19, 20, tzinfo=TIMEZONE)
    thursday = wednesday + timedelta(days=1)
    assert prep_key(wednesday, price_enabled=True) == "wildcard-pitch"
    assert prep_key(thursday, price_enabled=True) == "free-hit-pitch"
    assert prep_key(wednesday + timedelta(minutes=26), price_enabled=True) is None
    assert prep_key(wednesday-timedelta(hours=1, minutes=45), price_enabled=True) == "wildcard-pitch"
    assert needs_preparation("wildcard-pitch", wednesday, tmp_path, tmp_path)
    save_journal(tmp_path/"deliveries.json", {"2026-12-16:wildcard-pitch": {"telegram_send_pending": True}})
    assert not needs_preparation("wildcard-pitch", wednesday, tmp_path, tmp_path)
