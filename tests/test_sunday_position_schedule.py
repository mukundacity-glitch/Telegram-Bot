"""End-to-end scheduling contracts for permanent Sunday Position Watch #3."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from vortex import autonomous_runner, bot, outbox, scheduled_dispatch
from vortex.autonomous_schedule import SLOTS
from vortex.graphic_numbers import graphic_key, graphic_label
from vortex.schedule import POSITION_WATCH, RETIRED_POSITION_WATCHES, TIMEZONE, legacy_slots, resolve_slot
from vortex.telegram_spacing import GAP

TUESDAY = datetime(2026, 12, 15, 7, tzinfo=TIMEZONE)
CRON = "0 7 * * 2"
KEY = f"{TUESDAY.date()}:{POSITION_WATCH}"


@pytest.mark.parametrize("when,utc_hour", [(TUESDAY,12), (datetime(2027,7,20,7,tzinfo=TIMEZONE),11)])
def test_tuesday_position_slot_has_no_nominal_collision_in_est_or_edt(when, utc_hour):
    assert when.astimezone(timezone.utc).hour == utc_hour
    assert resolve_slot("auto", CRON, when) == POSITION_WATCH
    assert resolve_slot("auto", "15 7 * * 2", when + timedelta(minutes=15)) == POSITION_WATCH
    assert "daily_stats" not in legacy_slots(when)
    assert legacy_slots(when)[POSITION_WATCH] == (7, 0)
    assert POSITION_WATCH not in legacy_slots(when + timedelta(days=1))
    for when_invalid in (when - timedelta(seconds=1), when + timedelta(days=1)):
        # The scheduler only resolves time at minute precision; :59 prior minute still blocks.
        with pytest.raises(ValueError, match="Tuesday from 07:00"):
            resolve_slot("auto", CRON, when_invalid)
    with pytest.raises(ValueError, match="scheduled due queue only"):
        resolve_slot(POSITION_WATCH, None, when)
    assert not RETIRED_POSITION_WATCHES & {s.edition for s in SLOTS}


def test_due_queue_dedups_and_resumes_only_known_missing_discord():
    def jobs(when, ledger, checks):
        return [job for job in scheduled_dispatch.legacy_jobs(when, ledger, checks) if job[2] == POSITION_WATCH]
    expected = [(TUESDAY, KEY, POSITION_WATCH, CRON)]
    assert not jobs(TUESDAY - timedelta(minutes=1), {}, {})
    assert jobs(TUESDAY, {}, {}) == expected
    assert jobs(TUESDAY + timedelta(minutes=28), {}, {}) == expected
    assert not jobs(TUESDAY + timedelta(days=1), {}, {})
    held = {KEY: {"status": "held", "attempts": 1}}
    assert jobs(TUESDAY, {KEY: {"delivered": True}}, held) == expected
    for flag in ("discord_delivered", "discord_send_pending"):
        assert not jobs(TUESDAY, {KEY: {"delivered": True, flag: True}}, held)
    assert not jobs(TUESDAY, {}, {KEY: {"status": "held", "attempts": 3}})


@pytest.mark.parametrize("edition", [POSITION_WATCH, *sorted(RETIRED_POSITION_WATCHES)])
def test_former_outbox_and_manual_senders_can_never_replay(edition, tmp_path, monkeypatch):
    record = {"task": "task1", "edition": edition, "publish_at": TUESDAY.isoformat(),
              "facts": {"extra": {"combined_weekly": True}}}
    assert outbox.retired_record(record)
    with pytest.raises(ValueError, match="Retired edition"):
        outbox.validate(record, now=TUESDAY)
    monkeypatch.setattr(outbox, "QUEUE", tmp_path)
    (tmp_path / "old-watch.json").write_text(json.dumps(record))
    assert list(outbox.queued_files(TUESDAY)) == []
    with pytest.raises(ValueError, match=r"(retired|scheduled due queue only)"):
        autonomous_runner.run(edition=edition, manual=True, now=TUESDAY)
    workflow = (Path(__file__).parents[1] / ".github/workflows/telegram-daily.yml").read_text()
    assert f"          - {edition}" not in workflow
    assert graphic_key(edition, 6) == (POSITION_WATCH if edition == POSITION_WATCH else None)
    if edition == POSITION_WATCH:
        assert graphic_label(edition) == "3/62"
    else:
        with pytest.raises(ValueError):
            graphic_label(edition)


def _route(tmp_path, monkeypatch):
    calls = []
    telegram = object()
    discord = object()
    snapshot = object()
    monkeypatch.setattr(bot, "ROOT", tmp_path)
    monkeypatch.setattr(bot, "STATE", tmp_path / "state")
    monkeypatch.setattr(bot, "OUTPUT", tmp_path / "output")
    monkeypatch.setattr(bot, "TelegramClient", lambda: telegram)
    monkeypatch.setattr(bot, "DiscordWebhookClient", lambda: discord)
    monkeypatch.setattr(bot, "generate", lambda *_: pytest.fail("used former generator"))
    monkeypatch.setitem(sys.modules, "vortex.sunday_position_delivery",
                        SimpleNamespace(publish=lambda **kw: calls.append(kw) or 0))
    return calls, snapshot, telegram, discord


def test_production_dispatch_uses_new_dual_publisher_only(tmp_path, monkeypatch):
    from vortex import delivery_preflight
    calls, snapshot, telegram, discord = _route(tmp_path, monkeypatch)
    checks = []
    monkeypatch.setattr(delivery_preflight, "assert_dual_destinations", lambda: checks.append(True))
    monkeypatch.setenv("DUAL_PUBLISH_ENABLED", "false")  # No Telegram-only fallback for new #3.
    audit = {}
    assert bot.run("auto", CRON, snapshot=snapshot, now=TUESDAY, audit=audit) == 0
    assert checks == [True]
    assert calls == [dict(snapshot=snapshot, now=TUESDAY, key=KEY, journal=bot.STATE / "deliveries.json",
                          assets=bot.ROOT / "outbox" / "assets", telegram=telegram, discord=discord,
                          preview=False, audit=audit)]


def test_missing_destinations_fail_closed_but_preview_uses_zero_transports(tmp_path, monkeypatch):
    from vortex import delivery_preflight
    calls, snapshot, _, _ = _route(tmp_path, monkeypatch)
    monkeypatch.setattr(bot, "TelegramClient", lambda: pytest.fail("connected Telegram"))
    monkeypatch.setattr(bot, "DiscordWebhookClient", lambda: pytest.fail("connected Discord"))
    def reject():
        raise RuntimeError("missing destinations")
    monkeypatch.setattr(delivery_preflight, "assert_dual_destinations", reject)
    audit = {}
    assert bot.run("auto", CRON, snapshot=snapshot, now=TUESDAY, audit=audit) == 1
    assert "verified Telegram and Discord" in audit["error"]
    assert calls == []
    assert bot.run(f"preview-{POSITION_WATCH}", snapshot=snapshot, now=TUESDAY) == 0
    assert calls == [dict(snapshot=snapshot, now=TUESDAY, key=KEY, journal=bot.STATE / "deliveries.json",
                          assets=bot.OUTPUT, telegram=None, discord=None, preview=True, audit=None)]


@pytest.mark.parametrize("receipt,expected", [({"delivered": True},0), ({"telegram_send_pending": True},1)])
def test_same_day_cutover_never_duplicates_old_delivery(tmp_path, monkeypatch, receipt, expected):
    from vortex import delivery_preflight
    calls, snapshot, _, _ = _route(tmp_path, monkeypatch)
    monkeypatch.setattr(delivery_preflight, "assert_dual_destinations", lambda: None)
    bot.write_state(bot.STATE / "autonomous_editions.json",
                    {f"{TUESDAY.date()}:task1:{POSITION_WATCH}:GW15": {"identity": "old"}})
    bot.write_state(bot.STATE / "chatgpt_deliveries.json", {"old:page1": receipt})
    assert bot.run("auto", CRON, snapshot=snapshot, now=TUESDAY, audit={}) == expected
    assert calls == []

def test_dispatcher_does_not_consume_attempt_when_sender_is_in_shared_cooldown(tmp_path, monkeypatch):
    from vortex import delivery_preflight
    from vortex.telegram_spacing import DeliveryDeferred

    _, snapshot, _, _ = _route(tmp_path, monkeypatch)
    monkeypatch.setattr(delivery_preflight, "assert_dual_destinations", lambda: None)
    def defer(**kwargs):
        raise DeliveryDeferred(TUESDAY + GAP)
    monkeypatch.setitem(sys.modules, "vortex.sunday_position_delivery", SimpleNamespace(publish=defer))
    monkeypatch.setattr(scheduled_dispatch, "write_state", lambda *_: pytest.fail("recorded attempt"))
    checks = {}
    with pytest.raises(DeliveryDeferred) as exc:
        scheduled_dispatch.legacy_delivery(TUESDAY, snapshot, KEY, CRON, checks)
    assert exc.value.until == TUESDAY + GAP
    assert checks == {}
