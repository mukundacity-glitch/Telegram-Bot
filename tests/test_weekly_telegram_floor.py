from datetime import date, timedelta

from vortex.edition_audit import weekly_telegram_floor, telegram_publications
from vortex.fixture_schedule import eastern_at
from vortex.graphic_numbers import ACTIVE_UPDATED_NUMBERS, UPDATED_POSTS
from vortex.syndication import save_journal

START = date(2026,12,20)
END = eastern_at(START+timedelta(days=7),0)


def receipt(mid, at, **extra):
    return {"delivered":True,"telegram_message_id":mid,
            "telegram_delivered_at":at.isoformat(),**extra}


def test_floor_counts_recurring_publications_without_cap(tmp_path):
    rows = {}
    for number in ACTIVE_UPDATED_NUMBERS - {11,13,28,29}:
        rows[f"{START}:{UPDATED_POSTS[number-1]}"] = receipt(number,eastern_at(START,8))
    for offset in range(7):
        day = START + timedelta(days=offset)
        rows[f"daily-price-confirmed-{day:%Y%m%d}T1200Z"] = receipt(100+offset,eastern_at(day,7))
    rows[f"{START}:price-prediction"] = receipt(200,eastern_at(START,18))
    save_journal(tmp_path/"deliveries.json",rows)
    save_journal(tmp_path/"news_deliveries.json",{"rotation:2026-12-23:GW17":receipt(201,eastern_at(START+timedelta(days=3),13))})
    save_journal(tmp_path/"deadline_market_receipts.json",{"market-vortex:2026-27:GW17:final":receipt(202,eastern_at(START+timedelta(days=5),19))})
    report = weekly_telegram_floor(tmp_path,END,start=START)
    assert report["confirmed"] == 36
    assert report["status"] == "met" and report["remaining"] == 0
    assert report["missing_categories"] == [28]
    save_journal(tmp_path/"transferdesk_receipts.json",{"transfer-desk:weekly-status:2026-12-20":receipt(203,eastern_at(START+timedelta(days=6),12))})
    report = weekly_telegram_floor(tmp_path,END,start=START)
    assert report["confirmed"] == 37 and report["missing_categories"] == []


def test_album_split_alias_uncertain_and_boundary(tmp_path):
    at = eastern_at(START,8)
    split = {"telegram_delivery_format":"inline-photo-and-text","telegram_photo_message_id":10,"telegram_text_message_id":12}
    rows = {
        f"{START}:elite:page1":receipt(10,at,**split),
        f"{START}:elite:page2":receipt(11,at,**{**split,"telegram_photo_message_id":11}),
        f"{START}:daily_stats":receipt(12,at+timedelta(minutes=1)),
        f"{START}:form-minutes-targets":receipt(13,at,telegram_send_pending=True),
        f"{START}:notebook-xg":receipt(14,at,telegram_delivery_format="inline-photo-and-text",telegram_photo_message_id=14),
        f"{START}:notebook-defcon:page1":receipt(15,at),
        f"{START}:notebook-defcon:page2":{"telegram_album_pending":True},
        f"{START}:notebook-game-state":receipt(16,END),
        f"{START}:notebook-opponent-exploit":receipt(17,at,removed=True),
    }
    save_journal(tmp_path/"deliveries.json",rows)
    report = weekly_telegram_floor(tmp_path,END,start=START)
    assert report["confirmed"] == 1 and report["status"] == "breached"
    assert report["remaining"] == 31
    assert weekly_telegram_floor(tmp_path,at,start=START)["status"] == "in-progress"
    assert weekly_telegram_floor(tmp_path,END,start=START+timedelta(days=7))["confirmed"] == 1


def test_transition_not_subject_to_full_week_floor(tmp_path):
    start = date(2026,12,15)
    assert weekly_telegram_floor(tmp_path,END,start=start)["status"] == "historical-or-transition"
