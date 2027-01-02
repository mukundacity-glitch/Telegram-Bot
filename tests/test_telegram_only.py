from vortex import delivery_policy, syndication, delivery_preflight

def test_telegram_only_does_not_require_discord(monkeypatch):
    monkeypatch.setenv("FPL_TELEGRAM_ONLY","true")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN","test-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID","-1001")
    monkeypatch.delenv("DISCORD_WEBHOOK_URL",raising=False)
    delivery_preflight.assert_dual_destinations()
    def unavailable():
        raise AssertionError("Discord factory must not run")
    assert delivery_policy.discord_transport(unavailable) is None

def test_telegram_only_receipt_dedup_and_retry(tmp_path,monkeypatch):
    import pytest
    monkeypatch.setenv("FPL_TELEGRAM_ONLY","true")
    class Telegram:
        calls=0
        def send_text(self,text):
            self.calls+=1
            if self.calls==1:
                raise RuntimeError("known failure")
            return 1234
    class Discord:
        def send(self,*args):
            raise AssertionError("Direct Discord publishing disabled")
    tg=Telegram()
    path=tmp_path/"receipts.json"
    post=syndication.NewsPost("test","Test","Verified text",16)
    with pytest.raises(RuntimeError):
        syndication.publish_shared(post,path,tg,Discord())
    result=syndication.publish_shared(post,path,tg,Discord())
    assert delivery_policy.complete(result)
    assert result["telegram_message_id"]==1234
    assert not result.get("discord_delivered")
    assert not result.get("discord_message_id")
    syndication.publish_shared(post,path,tg,Discord())
    assert tg.calls==2
    result["discord_send_pending"]=True
    assert delivery_policy.complete(result)
    assert not delivery_policy.uncertain(result)
    assert not delivery_policy.complete({"delivered": True, "telegram_message_id": None})
