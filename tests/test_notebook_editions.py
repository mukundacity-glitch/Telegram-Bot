from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from vortex.graphic_numbers import graphic_label, graphic_key, updated_label
from vortex.notebook_delivery import publish
from vortex.notebook_slots import ET, SLOTS
from vortex.outbox import retired_record
from vortex.scheduled_dispatch import legacy_jobs, dispatch_priority
from vortex.schedule import legacy_slots, resolve_slot

SUNDAY = datetime(2026, 12, 13, tzinfo=ET)


@pytest.mark.parametrize("start", [SUNDAY, datetime(2027, 7, 18, tzinfo=ET)])
def test_slots_match_exact_local_clocks_without_a_second_publisher(start):
    expected = [(1, 10, 0), (1, 14, 0), (1, 18, 45), (1, 20, 0), (2, 8, 0)]
    for i, (slot, (day, hour, minute)) in enumerate(zip(SLOTS, expected, strict=True), 4):
        now = (start + timedelta(days=day+1)).replace(hour=hour, minute=minute)
        assert (slot.weekday, slot.hour, slot.minute) == (day, hour, minute)
        assert updated_label(slot.key) == f"{i}/32"
        key = f"{now.date()}:{slot.key}"
        cron = f"{minute} {hour} * * {(day+1)%7}"
        assert resolve_slot("auto", cron, now) == slot.key
        assert not slot.due(now - timedelta(seconds=1))
        assert not slot.due(now + timedelta(days=1))
        assert slot.key in legacy_slots(now)
        assert (now, key, slot.key, cron) in legacy_jobs(now, {}, {})
        assert not any(job[2] == slot.key for job in legacy_jobs(
            now, {key: {"delivered": True, "discord_delivered": True}}, {}))
        assert retired_record({"edition": slot.key})
    assert graphic_label("review") == "11/62"


def test_old_editions_stay_blocked_without_removing_unrelated_subeditions():
    monday = SUNDAY + timedelta(days=1)
    for slug in ("player-radar-comparison", "positional-vulnerability",
                 "defender-watch", "goalkeeper-striker-watch"):
        assert retired_record({"edition": slug})
        assert graphic_key(slug, 0) is None
    for slug in ("afternoon-rotation", "scouting-rotation"):
        assert retired_record({"edition": slug, "publish_at": monday.isoformat()})
        assert not retired_record({"edition": slug, "publish_at": SUNDAY.isoformat()})
        assert graphic_key(slug, 0) is None
        assert graphic_key(slug, 1)
    assert retired_record({"edition": "weekly-analysis", "facts": {"extra": {"day": 1}}})
    assert not retired_record({"edition": "weekly-analysis", "facts": {"extra": {"day": 2}}})


def test_notebook_priority_preserves_strict_windows():
    post = SUNDAY.replace(hour=20)
    notebook = (post, "legacy", "new", ("notebook-defcon", "cron"))
    old = (post, "editorial", "other", SimpleNamespace(edition="sunday-chance-watch"))
    strict = (post, "editorial", "strict", SimpleNamespace(edition="saturday-fdr-grid"))
    assert sorted([old, notebook, strict], key=lambda j: dispatch_priority(j, post)) == [strict, notebook, old]


def test_dual_retry_reuses_the_same_verified_png_and_never_sends_telegram_twice(tmp_path):
    calls = []
    def build(report, target, label):
        calls.append(report)
        assert label == "4/32"
        png = target / "source.png"
        tags = PngInfo()
        tags.add_text("vortex_graphic_number", label)
        Image.new("RGB", (4320, 7680), "#345678").save(png, pnginfo=tags)
        return png, "Fresh verified data. #FPL #FantasyPremierLeague #PremierLeague", {"gameweek": 15}

    class Discord:
        failed = False
        def send(self, post):
            assert post.telegram_document
            calls.append(post.image.read_bytes()[:64])
            if not self.failed:
                self.failed = True
                raise RuntimeError("Confirmed test failure")
            return "1200"

    def send_document(path, caption, title, gw):
        calls.append(path.read_bytes()[:64])
        assert caption.startswith("4/32") and gw == 15
        return 555

    journal = tmp_path / "deliveries.json"
    assets = tmp_path / "assets"
    when = (SUNDAY + timedelta(days=2)).replace(hour=10)
    kwargs = dict(journal=journal, assets=assets,
                  telegram=SimpleNamespace(send_shared_document=send_document),
                  discord=Discord(), generator=build)
    with pytest.raises(RuntimeError, match="Partial delivery"):
        publish("notebook-xg", when, **kwargs)
    assert publish("notebook-xg", when+timedelta(minutes=45), **kwargs) == 0
    assert calls[0] == "xG" and len(calls) == 4 and len(set(calls[1:])) == 1
    with next(assets.glob("*.png")).open("ab") as f:
        f.write(b"changed")
    with pytest.raises(ValueError, match="changed"):
        publish("notebook-xg", when, **kwargs)


def test_missing_data_never_contacts_destinations_or_writes_receipts(tmp_path):
    def bad(*args):
        raise ValueError("Unverified fixture coverage")
    with pytest.raises(ValueError, match="Unverified"):
        publish("notebook-xg", (SUNDAY + timedelta(days=2)).replace(hour=10), journal=tmp_path/"receipts.json",
                assets=tmp_path/"assets", telegram=object(), discord=object(), generator=bad)
    assert not list(tmp_path.glob("*.json"))
    assert not list((tmp_path/"assets").glob("*.png"))


def test_goal_archive_is_reusable_but_matches_are_revalidated(tmp_path):
    import json
    from vortex.notebook_reports import _persist_goal_archive, _restore_goal_archive, _verified_fotmob_fixture
    store, first, next_dir = tmp_path/"goals.json", tmp_path/"first", tmp_path/"next"
    first.mkdir()
    row = {"fixture_id": "22", "schema_version": 2, "home": "Home", "away": "Away",
           "kickoff": "2026-12-12T15:00:00Z", "score": [1, 0], "provider": "ESPN",
           "goals": [{"minute": 30, "side": "h"}]}
    (first/"fpl_22.json").write_text(json.dumps(row))
    (first/"fpl_999.json").write_text("bad")
    _persist_goal_archive(store, first)
    _restore_goal_archive(store, next_dir)
    assert list(next_dir.iterdir()) == [next_dir/"fpl_22.json"]
    timeline = _verified_fotmob_fixture({"id": 22, "kickoff_time": row["kickoff"]},
                                        "Home", "Away", (1, 0), {}, {}, next_dir)
    assert (timeline["drawing"], timeline["winning"], timeline["losing"]) == (30, 60, 0)


def test_retired_fotmob_cannot_be_selected_even_by_old_override(monkeypatch):
    from vortex import notebook_reports as reports
    monkeypatch.setattr(reports, "_secret", lambda *args: "FotMob,FBref,ESPN")
    assert reports._goal_source_order()[0] == "ESPN"
    assert "FotMob" not in reports._goal_source_order()
    assert "FotMob" not in reports._GOAL_PROVIDERS
    assert "FotMob" in reports.ARCHIVED_GOAL_SOURCES
