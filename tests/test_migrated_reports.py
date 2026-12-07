from datetime import datetime, timedelta, timezone
import hashlib

import pytest
from PIL import Image
from vortex import migrated_reports as m


def test_existing_queue_has_priority(monkeypatch):
    now = datetime(2026, 12, 2, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(m, "blocked_until", lambda now: None)
    report = {"queue_enumerated": True, "posts_due": 0, "status": "no-new-verified-content",
              "at": now.isoformat(), "next_due": {"trigger": (now + timedelta(hours=1)).isoformat()}}
    assert m.gap_available(report, now)
    assert not m.gap_available({**report, "posts_due": 1}, now)
    assert not m.gap_available({**report, "next_due": {"trigger": (now + timedelta(minutes=40)).isoformat()}}, now)
    monkeypatch.setattr(m, "blocked_until", lambda now: now + timedelta(minutes=5))
    assert not m.gap_available(report, now)


def test_verified_graphic_and_caption(tmp_path):
    image = tmp_path / "report.png"
    Image.new("RGB", (1920, 1080)).save(image)
    caption = tmp_path / "caption.txt"
    caption.write_text("FPL report #FPL")
    row = {"hashes": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (image, caption)}}
    assert m.verified_files(tmp_path, row) == ([image], "FPL report #FPL")
    caption.write_text("Modified")
    with pytest.raises(ValueError):
        m.verified_files(tmp_path, row)


def test_not_enabled_does_not_send(monkeypatch):
    monkeypatch.delenv("FPL_MIGRATED_REPORTS_ENABLED", raising=False)
    assert m.run() == 0


@pytest.fixture
def prepared_delivery(tmp_path, monkeypatch):
    import json
    now = datetime(2026, 12, 2, 17, tzinfo=timezone.utc)
    root = tmp_path
    queue = root / "queue"
    folder = queue / "one"
    folder.mkdir(parents=True)
    image = folder / "report.png"
    Image.new("RGB", (1920,1080)).save(image)
    caption = folder / "caption.txt"
    caption.write_text("Verified FPL report #FPL")
    row = {"key": "report:one", "kind": "projected_pre", "content_key": "facts-one", "due": now.isoformat(),
           "expires": (now+timedelta(hours=2)).isoformat(),
           "hashes": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (image,caption)}}
    (folder/"receipt.json").write_text(json.dumps(row))
    (root/"state").mkdir()
    m.save_journal(root/"state"/"scheduled_dispatch_status.json",
        {"queue_enumerated":True,"posts_due":0,"status":"no-new-verified-content",
         "at":now.isoformat(),"next_due":{"trigger":(now+timedelta(hours=1)).isoformat()}})
    monkeypatch.setattr(m,"ROOT",root)
    monkeypatch.setattr(m,"QUEUE",queue)
    monkeypatch.setattr(m,"RECEIPTS",root/"state"/"migrated.json")
    monkeypatch.setattr(m,"blocked_until",lambda now:None)
    monkeypatch.setattr(m,"checkpoint",lambda *args:None)
    snapshots=[]
    monkeypatch.setattr(m,"persist",lambda:snapshots.append(m.load_journal(m.RECEIPTS)))
    monkeypatch.setenv("FPL_MIGRATED_REPORTS_ENABLED","true")
    monkeypatch.setenv("GITHUB_REF","refs/heads/main")
    monkeypatch.setenv("GITHUB_EVENT_NAME","schedule")
    return now,snapshots


def test_confirmed_delivery_has_persisted_fence_and_cannot_replay(prepared_delivery):
    from unittest.mock import Mock
    now,snapshots=prepared_delivery
    client=Mock()
    client._request.return_value={"result":{"message_id":123}}
    assert m.run(now,client=client,clock=lambda:now)==1
    assert snapshots[0]["report:one"]["status"]=="attempted"
    assert snapshots[-1]["report:one"]["telegram_message_ids"]==[123]
    assert m.run(now,client=client,clock=lambda:now)==0
    assert client._request.call_count==1


def test_uncertain_delivery_is_fenced(prepared_delivery):
    from unittest.mock import Mock
    now,snapshots=prepared_delivery
    client=Mock()
    client._request.side_effect=RuntimeError("unknown acceptance")
    with pytest.raises(RuntimeError):
        m.run(now,client=client,clock=lambda:now)
    assert snapshots[-1]["report:one"]["status"]=="attempted"
    assert m.run(now,client=client,clock=lambda:now)==0
    assert client._request.call_count==1


def test_confirmed_rejection_can_retry(prepared_delivery):
    from unittest.mock import Mock
    now,snapshots=prepared_delivery
    client=Mock()
    error=RuntimeError("definite rejection")
    error.confirmed_rejection=True
    client._request.side_effect=error
    with pytest.raises(RuntimeError):
        m.run(now,client=client,clock=lambda:now)
    assert snapshots[-1]["report:one"]["status"]=="rejected"
    client._request.side_effect=None
    client._request.return_value={"result":{"message_id":124}}
    assert m.run(now,client=client,clock=lambda:now)==1


def test_idle_news_check_can_release_spare_slot_but_stale_pass_cannot(monkeypatch):
    now=datetime(2026,12,2,17,tzinfo=timezone.utc)
    monkeypatch.setattr(m,"blocked_until",lambda now:None)
    report={"queue_enumerated":True,"posts_due":1,"posts_processed":1,
            "queue_items_unprocessed":0,"new_posts":0,"posts_generated":0,
            "status":"no-new-verified-content","at":now.isoformat(),
            "next_due":{"trigger":(now+timedelta(hours=1)).isoformat()}}
    assert m.gap_available(report,now,now)
    assert not m.gap_available(report,now+timedelta(seconds=1),now+timedelta(seconds=1))
    assert not m.gap_available({**report,"posts_retry_pending":1},now,now)
    assert not m.gap_available({**report,"queue_items_unprocessed":1},now,now)

def test_delivery_stamps_verified_copy_not_queue_original(prepared_delivery):
    from unittest.mock import Mock
    now, _ = prepared_delivery
    original = m.QUEUE / "one" / "report.png"
    original_bytes = original.read_bytes()
    client = Mock()

    def send(method, data, files):
        assert method == "sendPhoto"
        with Image.open(files["photo"][1]) as image:
            assert image.info["vortex_graphic_number"] == "54/62"
            assert image.size == (1920, 1080)
        return {"result": {"message_id": 123}}

    client._request.side_effect = send
    assert m.run(now, client=client, clock=lambda:now) == 1
    assert original.read_bytes() == original_bytes
