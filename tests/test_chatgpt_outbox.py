from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import pytest
from PIL import Image
from vortex import outbox
from vortex.publishing_window import allowed

NOW = datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)


def record(tmp_path):
    image = tmp_path / 'outbox/assets/graphic.png'
    image.parent.mkdir(parents=True)
    Image.new('RGB', (1920, 1080), '#03182a').save(image)
    return {'task': 'task1', 'edition': 'form-targets', 'season': '2026-27',
            'gameweek': 10, 'generated_at': NOW.isoformat(), 'publish_at': NOW.isoformat(),
            'deadline': (NOW+timedelta(days=3)).isoformat(), 'qa_passed': True,
            'sources': ['https://fantasy.premierleague.com/api/bootstrap-static/'],
            'facts': {'player_ids': [12], 'minutes': 800},
            'title': 'FORM TARGETS', 'caption': 'Fact\nNext fixture\nDecision\nHOLD\n#FPL #FPLVortex #GW10 #FPLTips',
            'images': ['outbox/assets/graphic.png']}


def test_window_handles_dst_and_runs_0500_to_0400_eastern():
    assert allowed(datetime(2026, 11, 3, 8, 59, tzinfo=timezone.utc))     # 03:59 EST
    assert not allowed(datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc))   # 04:00 EST
    assert not allowed(datetime(2026, 11, 3, 9, 59, tzinfo=timezone.utc))  # 04:59 EST
    assert allowed(datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc))      # 05:00 EST
    assert allowed(datetime(2026, 7, 3, 7, 59, tzinfo=timezone.utc))      # 03:59 EDT
    assert not allowed(datetime(2026, 7, 3, 8, 0, tzinfo=timezone.utc))    # 04:00 EDT
    assert allowed(datetime(2026, 7, 3, 9, 0, tzinfo=timezone.utc))       # 05:00 EDT

def test_stale_and_external_assets_rejected(tmp_path):
    r = record(tmp_path)
    r['generated_at'] = (NOW-timedelta(hours=4)).isoformat()
    with pytest.raises(ValueError, match='stale'):
        outbox.validate(r, tmp_path, NOW)
    r['generated_at'] = NOW.isoformat()
    r['images'] = ['../../secrets.png']
    with pytest.raises(ValueError, match='Only committed'):
        outbox.validate(r, tmp_path, NOW)


def test_cosmetic_change_cannot_create_new_delivery_identity(tmp_path):
    r = record(tmp_path)
    original = outbox.validate(r, tmp_path, NOW)[0]
    r['caption'] = r['caption'].replace('Fact', 'Updated design')
    r['generated_at'] = (NOW-timedelta(minutes=1)).isoformat()
    assert outbox.validate(r, tmp_path, NOW)[0] == original


def test_partial_delivery_retries_only_missing_platform(tmp_path, monkeypatch):
    r = record(tmp_path)
    (tmp_path/'outbox/edition.json').write_text(json.dumps(r))
    monkeypatch.setattr(outbox, 'ROOT', tmp_path)
    monkeypatch.setattr(outbox, 'QUEUE', tmp_path/'outbox')
    monkeypatch.setattr(outbox, 'RECEIPTS', tmp_path/'receipts.json')
    monkeypatch.setattr(outbox, 'STATUS', tmp_path/'status.json')
    sent = []
    class Telegram:
        def send_shared_png(self, *args):
            sent.append('telegram'); return 171
        send_png = send_shared_png
    class Discord:
        fail = True
        def send(self, post):
            if self.fail: raise RuntimeError('temporary destination failure')
            sent.append('discord'); return '456'
    d = Discord()
    assert outbox.run(NOW, Telegram(), d) == 1
    d.fail = False
    assert outbox.run(NOW, Telegram(), d) == 0
    assert outbox.run(NOW, Telegram(), d) == 0
    assert sent == ['telegram', 'discord']


def test_outside_window_never_attempts_transport(tmp_path, monkeypatch):
    monkeypatch.setattr(outbox, 'QUEUE', tmp_path)
    assert outbox.run(datetime(2026, 11, 3, 9, 15, tzinfo=timezone.utc)) == 0

def test_due_delivery_failure_is_not_reported_as_green_success(tmp_path, monkeypatch):
    r = record(tmp_path)
    (tmp_path/'outbox/edition.json').write_text(json.dumps(r))
    monkeypatch.setattr(outbox, 'ROOT', tmp_path)
    monkeypatch.setattr(outbox, 'QUEUE', tmp_path/'outbox')
    monkeypatch.setattr(outbox, 'RECEIPTS', tmp_path/'receipts.json')
    monkeypatch.setattr(outbox, 'STATUS', tmp_path/'status.json')

    class UnavailableTelegram:
        def send_shared_png(self, *args):
            raise RuntimeError('transport rejected')
        send_png = send_shared_png

    class UnavailableDiscord:
        def send(self, post):
            raise RuntimeError('webhook rejected')

    assert outbox.run(NOW, UnavailableTelegram(), UnavailableDiscord()) == 1
    status = json.loads((tmp_path/'status.json').read_text())
    assert status['edition.json']['status'] == 'held'
    assert not (tmp_path/'receipts.json').exists()


def test_repeated_historical_hold_does_not_churn_status_file(tmp_path, monkeypatch):
    r = record(tmp_path)
    r['generated_at'] = (NOW-timedelta(hours=5)).isoformat()
    (tmp_path/'outbox/stale.json').write_text(json.dumps(r))
    monkeypatch.setattr(outbox, 'ROOT', tmp_path)
    monkeypatch.setattr(outbox, 'QUEUE', tmp_path/'outbox')
    monkeypatch.setattr(outbox, 'RECEIPTS', tmp_path/'receipts.json')
    monkeypatch.setattr(outbox, 'STATUS', tmp_path/'status.json')
    assert outbox.run(NOW) == 0
    first = (tmp_path/'status.json').read_bytes()
    assert outbox.run(NOW+timedelta(minutes=15)) == 0
    assert (tmp_path/'status.json').read_bytes() == first


def test_same_caption_new_identity_reuses_confirmed_platform_receipts(tmp_path):
    from vortex.syndication import NewsPost, publish_shared
    calls = []
    class Telegram:
        def send_text(self, caption):
            calls.append(("telegram", caption))
            return 17
    class Discord:
        def send(self, post):
            calls.append(("discord", post.caption))
            return "discord-17"
    journal = tmp_path / "receipts.json"
    first = NewsPost(identity="first", title="Test", caption="One verified caption", gameweek=10)
    second = NewsPost(identity="different-id", title="Test", caption=" One   verified  caption ", gameweek=10)
    assert publish_shared(first, journal, Telegram(), Discord())["delivered"] is True
    result = publish_shared(second, journal, Telegram(), Discord())
    assert result["discord_delivered"] and result["delivered"]
    assert len(calls) == 2


def test_matching_album_under_other_identity_cannot_republish(tmp_path):
    from vortex.syndication import publish_album
    calls = []
    class Telegram:
        def send_album(self, images, caption):
            calls.append("telegram")
            return [101, 102]
    class Discord:
        def send_album(self, images, caption):
            calls.append("discord")
            return "discord-album-101"
    ledger = tmp_path / "receipts.json"
    images = [tmp_path / "one.png", tmp_path / "two.png"]
    publish_album("identity-one", images, "Same verified album", ledger, Telegram(), Discord())
    with pytest.raises(RuntimeError, match="Equivalent album"):
        publish_album("identity-two", images, "Same verified album", ledger, Telegram(), Discord())
    assert calls == ["telegram", "discord"]


def test_discord_transport_timeout_does_not_replay_under_new_identity(tmp_path):
    import requests
    from vortex.syndication import NewsPost, publish_shared
    calls = []
    class Telegram:
        def send_text(self, caption):
            calls.append("telegram")
            return 90
    class Discord:
        def send(self, post):
            calls.append("discord")
            raise requests.ReadTimeout("acceptance unknown")
    ledger = tmp_path / "receipts.json"
    one = NewsPost(identity="id1", title="Test", caption="One exact verified caption", gameweek=10)
    two = NewsPost(identity="id2", title="Test", caption="One exact verified caption", gameweek=10)
    with pytest.raises(RuntimeError, match="Partial delivery"):
        publish_shared(one, ledger, Telegram(), Discord())
    assert json.loads(ledger.read_text())["id1"]["discord_send_pending"] is True
    with pytest.raises(RuntimeError, match="Partial delivery"):
        publish_shared(two, ledger, Telegram(), Discord())
    assert calls == ["telegram", "discord"]


def test_due_outbox_drains_in_time_order_after_a_failed_item(tmp_path, monkeypatch):
    first = record(tmp_path)
    second = {**first, 'publish_at': (NOW - timedelta(minutes=10)).isoformat(),
              'facts': {'player_ids': [13]}, 'caption': first['caption'].replace('Fact', 'Earlier fact')}
    queue = tmp_path / 'outbox'
    (queue / 'a.json').write_text(json.dumps(first))
    (queue / 'z.json').write_text(json.dumps(second))
    for name, path in {
        'ROOT': tmp_path, 'QUEUE': queue, 'RECEIPTS': tmp_path / 'receipts.json',
        'STATUS': tmp_path / 'status.json',
    }.items():
        monkeypatch.setattr(outbox, name, path)
    attempted = []

    class Telegram:
        def send_png(self, image, caption, title, gw):
            attempted.append(caption.splitlines()[0])
            if caption.startswith('Earlier'):
                raise RuntimeError('Telegram rejected the earlier item')
            return 171

    class Discord:
        def send(self, post):
            return 'discord-456'

    assert outbox.run(NOW, Telegram(), Discord()) == 1
    assert attempted == ['Earlier fact', 'Fact']
    status = json.loads(outbox.STATUS.read_text())
    assert status['z.json']['attempts'] == 1
    assert status['a.json']['status'] == 'delivered'


def test_explicit_press_discord_only_never_constructs_or_sends_telegram(tmp_path, monkeypatch):
    r = record(tmp_path)
    r.update(task='press_news', edition='verified-press-availability', delivery='discord-only', pre_deadline=True)
    queue = tmp_path/'outbox'
    file = queue/'press.json'
    file.write_text(json.dumps(r))
    for name, path in {'ROOT': tmp_path, 'QUEUE': queue, 'RECEIPTS': tmp_path/'receipts.json', 'STATUS': tmp_path/'status.json'}.items():
        monkeypatch.setattr(outbox, name, path)
    def forbidden():
        pytest.fail('Telegram constructor called for Discord-only press')
    monkeypatch.setattr(outbox, 'TelegramClient', forbidden)
    calls = []
    class Discord:
        def send(self, post):
            calls.append(post.identity)
            return '123456'
    assert outbox.run(NOW, discord=Discord(), manual=True, target_file=file) == 0
    assert outbox.run(NOW, discord=Discord(), manual=True, target_file=file) == 0
    assert len(calls) == 1
    receipt = json.loads(outbox.RECEIPTS.read_text())[calls[0]]
    assert receipt['discord_message_id'] == '123456'
    assert not receipt.get('delivered') and not receipt.get('telegram_message_id')


def test_press_discord_only_cannot_bypass_window_or_apply_to_other_slots(tmp_path):
    r = record(tmp_path)
    r['delivery'] = 'discord-only'
    with pytest.raises(ValueError, match='scoped'):
        outbox.validate(r, tmp_path, NOW)
    r.update(task='press_news', pre_deadline=True)
    outside = datetime(2026, 11, 3, 9, 30, tzinfo=timezone.utc)
    r.update(generated_at=outside.isoformat(), publish_at=outside.isoformat())
    with pytest.raises(ValueError, match='approved due publication window'):
        outbox.validate(r, tmp_path, outside, allow_outside_window=True)
