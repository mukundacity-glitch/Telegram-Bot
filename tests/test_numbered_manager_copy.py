from vortex.graphic_numbers import UPDATED_POSTS
from vortex.numbered_copy import TOPICS, edition_for, manager_copy
from vortex.telegram_copy import character_count
from vortex.syndication import NewsPost, publish_shared, load_journal

def test_all_32_have_topic_specific_copy_rules():
    assert len(UPDATED_POSTS) == len(TOPICS) == 32
    assert set(UPDATED_POSTS) == set(TOPICS)
    for key in UPDATED_POSTS:
        assert edition_for("2026-12-08:" + key) == key
        if key in {"migrated-confirmed-price", "price-prediction", "fri-fh-spotlight"}:
            continue
        caption = "4/32 • GW15 Board\nPlayer A has 5.2 xG. Check fixtures before buying. Follow @FPLVORTEXM on X for more.\n#FPL #Old #Other #Extra"
        result = manager_copy("2026-12-08:" + key, caption, 15)
        assert result.startswith("GW15 ")
        assert "Player A has 5.2 xG." in result
        assert "Follow" not in result and "@FPLVORTEXM" not in result
        assert result.count("#") == 3 and character_count(result) <= 280
        assert not result.startswith("4/32")

def test_special_identity_routes_and_preserved_approved_caption():
    assert edition_for("rotation:2026-12-08") == "news-rotation-planner"
    assert edition_for("transfer-desk:123") == "confirmed-transfer-desk"
    assert edition_for("market-vortex:2026-27:GW15:final") == "deadline-market-forecast"
    assert edition_for("daily-price-confirmed-20261208T1200Z") == "migrated-confirmed-price"
    assert edition_for("daily-price-warning-20261208T2300Z") == "price-prediction"
    assert manager_copy("2026-12-11:fri-fh-spotlight", "Approved original") == "Approved original"
    assert manager_copy("unrelated:123", "Original unrelated") == "Original unrelated"

def test_both_platforms_share_frozen_copy_without_changing_source_digest(tmp_path, monkeypatch):
    from vortex.syndication import _caption_digest
    monkeypatch.setenv("FPL_REFRESHED_ONLY", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    sent = []
    class Telegram:
        def send_text(self, text):
            sent.append(("tg", text))
            return 1
    class Discord:
        def send(self, post):
            sent.append(("dc", post.caption))
            return 2
    caption = "3/32 | GW15\nPlayer A has 5.2 xG. Follow @FPLVORTEXM on X.\n#FPL #Other #Extra #Fourth"
    post = NewsPost("2026-12-08:form-minutes-targets", "Form", caption, 15)
    path = tmp_path / "receipts.json"
    publish_shared(post, path, Telegram(), Discord())
    assert len(sent) == 2 and sent[0][1] == sent[1][1]
    assert sent[0][1].count("#") == 3
    receipt = load_journal(path)[post.identity]
    assert receipt["caption_sha256"] == _caption_digest(caption)
    assert receipt["manager_copy"] == sent[0][1]
    publish_shared(post, path, Telegram(), Discord())
    assert len(sent) == 2
