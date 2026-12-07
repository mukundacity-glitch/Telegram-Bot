from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from vortex.chip_pitch_delivery import NATIVE_SIZE, publish
from vortex.graphic_numbers import graphic_label
from vortex.schedule import TIMEZONE, resolve_slot
from vortex.syndication import load_journal


@pytest.mark.parametrize("key,hour,number", [
    ("wildcard-pitch", 18, "9/62"), ("free-hit-pitch", 21, "10/62"),
])
def test_fixed_keys_and_monday_only(key, hour, number):
    now = datetime(2026, 12, 7, hour, tzinfo=TIMEZONE)
    assert graphic_label(key) == number
    assert resolve_slot("auto", f"0 {hour} * * 1", now) == key
    for invalid in (now-timedelta(seconds=1), now+timedelta(days=1)):
        with pytest.raises(ValueError, match="Monday"):
            resolve_slot("auto", f"0 {hour} * * 1", invalid)
    with pytest.raises(ValueError, match="due queue only"):
        resolve_slot(key, None, now)


def test_wrong_gameweek_never_calls_any_transport(tmp_path):
    now = datetime(2026, 12, 7, 18, tzinfo=TIMEZONE)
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
            assert check.info["vortex_graphic_number"] == "10/62"
        assert caption.startswith("10/62") and gw == 15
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


def test_runtime_install_only_near_due_and_not_for_a_frozen_retry(tmp_path):
    from vortex.chip_pitch_delivery import needs_runtime
    from vortex.syndication import save_journal
    monday = datetime(2026, 12, 7, 18, tzinfo=TIMEZONE)
    journal = tmp_path/"deliveries.json"
    assert not needs_runtime(monday-timedelta(hours=2), journal)
    assert not needs_runtime(monday+timedelta(days=1), journal)
    assert needs_runtime(monday-timedelta(minutes=30), journal)
    save_journal(journal.with_name("chip_pitch_prepared.json"), {"2026-12-07:wildcard-pitch": {}})
    assert not needs_runtime(monday, journal)
    assert needs_runtime(monday.replace(hour=21), journal)
