"""Telegram-only production policy; no synthetic Discord receipts."""
import os

def telegram_only():
    return os.getenv("FPL_TELEGRAM_ONLY", "").lower() == "true"

def required_platforms():
    return (("delivered", "telegram_message_id", "telegram_delivered_at"),) if telegram_only() else (
        ("delivered", "telegram_message_id", "telegram_delivered_at"),
        ("discord_delivered", "discord_message_id", "discord_delivered_at"))

def telegram_confirmed(row):
    mid = row.get("telegram_message_id")
    return (row.get("delivered") is True and not isinstance(mid, bool)
            and str(mid).isdigit() and int(mid) > 0
            and not row.get("telegram_send_pending") and not row.get("telegram_album_pending")
            and not row.get("removed"))

def complete(row):
    return telegram_confirmed(row) if telegram_only() else bool(row.get("delivered") and row.get("discord_delivered"))

def uncertain(row):
    return bool(row.get("telegram_send_pending") or row.get("telegram_album_pending") or
                (not telegram_only() and (row.get("discord_send_pending") or row.get("discord_album_pending"))))

def discord_transport(factory):
    return None if telegram_only() else factory()
