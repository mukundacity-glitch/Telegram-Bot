from datetime import datetime, timedelta

from vortex import bot
from vortex.retire_elite_message import IDENTITY, SENT_AT, retire_replaced_elite


def test_delete_only_confirmed_old_elite_message(tmp_path):
    path = tmp_path / "deliveries.json"
    receipt = {"delivered": True, "timestamp": SENT_AT, "source": "Official FPL",
               "telegram_message_id": 12}
    bot.write_state(path, {IDENTITY: receipt, "unrelated": {**receipt, "telegram_message_id": 13}})
    calls = []

    class Telegram:
        chat_id = "test-chat"

        def verify_destination(self):
            pass

        def _post(self, method, data):
            calls.append((method, data["message_id"]))
            return {"result": True}

    client = Telegram()
    sent = datetime.fromisoformat(SENT_AT)
    retire_replaced_elite(client, path, sent + timedelta(hours=48))
    assert not calls
    retire_replaced_elite(client, path, sent + timedelta(hours=12))
    retire_replaced_elite(client, path, sent + timedelta(hours=13))
    assert calls == [("deleteMessage", 12)]
    assert bot.read_state(path)[IDENTITY]["telegram_deleted"]
    assert not bot.read_state(path)["unrelated"].get("telegram_deleted")
