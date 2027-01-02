"""Durable two-channel editions. The forecast is never dispatched outside T−1h."""
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
from tempfile import TemporaryDirectory

from PIL import Image

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .daily_price_data import _clock, with_recent_history
from .daily_price_schedule import confirmed_window, WARNING_WINDOW
from .graphic_numbers import updated_label
from .price_prediction_board import RequiredInput, SOURCE, UK, select_rows
from .syndication import NewsPost, publish_shared, load_journal, save_journal

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
MIN = timedelta(minutes=1)
COPY_VERSION = 2
KEYS = {"warning":"price-prediction", "confirmed":"migrated-confirmed-price"}


def _dt(stamp):
    t = datetime.fromisoformat(stamp)
    if t.tzinfo is None:
        raise RequiredInput("Timestamp without timezone")
    return t.astimezone(UTC)


def window(kind, snapshot, now):
    """Return (official update, scheduled dispatch) as UTC-aware datetimes."""
    if kind == "warning":
        raise RequiredInput("Edition #12 Price Watch is permanently retired")
    if kind != "confirmed":
        raise ValueError("Unknown daily price edition")
    try:
        if (now.tzinfo is None or snapshot.fetched_at.tzinfo is None
                or not timedelta(0) <= now-snapshot.fetched_at <= timedelta(minutes=15)):
            raise ValueError("stale official prices")
        deadlines = snapshot.game_config["settings"]["price_change_deadlines"]
        upcoming = _dt(deadlines[0])
        if not now < upcoming <= now+timedelta(hours=26):
            raise ValueError("invalid next cutoff")
    except (KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
        raise RequiredInput("Current official price snapshot unavailable") from exc
    day = now.astimezone(ET).date()
    # Observer's actual cutoff is authoritative; this date selects its edition.
    from .fixture_dispatch import live_enabled
    target = datetime.combine(day,time(7 if live_enabled(now) else 5),ET).astimezone(UTC)
    return upcoming, target


def _payload(kind, snapshot, now, root, upcoming, target):
    if kind == "warning":
        _, updated = _clock(snapshot, now)
        rises, falls = select_rows(snapshot, upcoming)
        def pack(rows):
            return [dict(id=r["player"]["id"],name=r["player"]["web_name"],
                         price_tenths=r["player"]["now_cost"],likelihood_band=r["likelihood"],
                         projected_threshold_progress_percent=r["projected"]) for r in rows]
        return dict(edition="daily-price-warning",source=SOURCE,update_at=upcoming.isoformat(),
                    target_at=target.isoformat(),source_updated_at=updated.isoformat(),
                    rises=pack(rises),falls=pack(falls))
    evidence = load_journal(root/"state/daily_price_evidence.json")
    p = evidence.get("confirmed_preview", {})
    if p.get("edition") != "daily-price-confirmed" or p.get("source") != SOURCE:
        raise RequiredInput("No verified overnight price changes")
    before, update, after = (_dt(p[k]) for k in ("last_before","update_at","first_after"))
    if (not before < update <= after <= now or update-before > timedelta(hours=2)
            or after-update > timedelta(hours=2)
            or update.astimezone(UK).date() != target.astimezone(UK).date()
            or (upcoming.astimezone(UK).date()-update.astimezone(UK).date()).days != 1
            or (not (p["rises"] or p["falls"]) and not p.get("compared_players"))):
        raise RequiredInput("No verified changes for this morning")
    history = list(evidence.get("confirmed_history", {}).values())
    history.extend(m.get("payload", {}) for m in load_journal(root/"state/daily_price_manifests.json").values())
    return with_recent_history(p, history, snapshot.players)


def _caption(kind, p):
    """One self-contained, manager-focused X-ready caption for both channels."""
    from .telegram_copy import fit_copy
    rises, falls = p["rises"], p["falls"]
    n, m = len(rises), len(falls)
    if kind == "confirmed":
        headline = "FPL PRICE CHANGES | LAST 24H"
        highlights = []
        for rows, verb in ((rises, "rises"), (falls, "falls")):
            if rows:
                row = rows[0]
                highlights.append(f"{row['name']} {verb} to £{row['to_tenths']/10:.1f}m.")
        count = f"{n} {'rise' if n == 1 else 'rises'}, {m} {'fall' if m == 1 else 'falls'} confirmed."
        takeaway = "Recheck your transfer budget; don't sell on price alone."
    else:
        headline = "FPL PRICE WATCH"
        highlights = []
        for rows, verb in ((rises, "rise"), (falls, "fall")):
            if rows:
                row = rows[0]
                highlights.append(f"{row['name']} (£{row['price_tenths']/10:.1f}m) could {verb}.")
        count = f"{n} rise, {m} fall candidates."
        takeaway = "Check team news first; threshold progress is not probability."
    body = " ".join([*highlights, count, takeaway])
    tags = "#FPL #FPLPriceChanges #FantasyPremierLeague"
    text = f"{headline}\n\n{body}\n\n{tags}"
    # Keep the actionable takeaway and forecast caveat even for very long names.
    if len(text.encode("utf-16-le")) // 2 > 280:
        text = f"{headline}\n\n{count} {takeaway}\n\n{tags}"
    return fit_copy(text)


def _telegram_copy(kind, p):
    return _caption(kind, p)


def _asset(root, m):
    image = root/"outbox/assets"/(m["identity"]+".png")
    if not image.exists() or sha256(image.read_bytes()).hexdigest() != m["sha256"]:
        raise RequiredInput("Original prepared image missing or changed")
    return image


def prepare(kind,snapshot,now,*,root=Path("."),renderer=None):
    """Prepare 10 min before the slot, or at dispatch; never contacts either channel."""
    root = Path(root)
    try:
        upcoming, target = window(kind,snapshot,now)
        end = min(upcoming,target+(WARNING_WINDOW if kind=="warning" else confirmed_window(now)))
        if not target - 10*MIN <= now < end:
            return dict(status="skipped",reason="outside preparation window")
        identity = f"daily-price-{kind}-{target:%Y%m%dT%H%MZ}"
        path = root/"state/daily_price_manifests.json"
        manifests = load_journal(path)
        p = _payload(kind,snapshot,now,root,upcoming,target)
        m = manifests.get(identity)
        if m:
            _asset(root,m)
            # If the official rows have changed, never send the outdated warm-up.
            core_changed = any(m["payload"].get(k) != p.get(k) for k in ("update_at","rises","falls"))
            prior = load_journal(root/"state/deliveries.json").get(identity)
            if prior:
                if core_changed:
                    raise RequiredInput("Delivered/pending edition no longer matches current data")
                return dict(status="prepared",manifest=m)
            if (not core_changed and m.get("copy_version") == COPY_VERSION
                    and all(m["payload"].get(k) == p.get(k) for k in ("older_rises","older_falls"))):
                return dict(status="prepared",manifest=m)
            # No channel was attempted. It is safe to replace an unsent warm-up.
        if renderer is None:
            from .daily_price_graphic import render as renderer
        folder = root/"outbox/assets"
        folder.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=folder) as d:
            temp = Path(d)/"original.png"
            renderer(p,snapshot,temp)
            if temp.stat().st_size > 10_000_000:
                raise RequiredInput("Original 8K PNG exceeds the common delivery limit")
            with Image.open(temp) as im:
                if im.format != "PNG" or im.size != (7680,4320):
                    raise RequiredInput("Original 8K UHD PNG required")
                im.verify()
            digest = sha256(temp.read_bytes()).hexdigest()
            temp.replace(folder/(identity+".png"))
        m = dict(identity=identity,target_at=target.isoformat(),gameweek=snapshot.gameweek(),
                 prepared_at=now.isoformat(),sha256=digest,payload=p,caption=_caption(kind,p),copy_version=COPY_VERSION)
        manifests[identity]=m
        save_journal(path,manifests)
        return dict(status="prepared",manifest=m)
    except (RequiredInput,KeyError,ValueError) as exc:
        return dict(status="skipped",reason=str(exc))


def publish(kind,snapshot,now,*,root=Path("."),renderer=None,sender=None,clock=None):
    """Two positive message IDs required. Interrupted/partial delivery keeps its identity."""
    root=Path(root)
    clock = clock or (lambda:datetime.now(UTC))
    try:
        upcoming,target=window(kind,snapshot,now)
    except RequiredInput as exc:
        return dict(status="skipped",reason=str(exc))
    end=min(upcoming,target+(WARNING_WINDOW if kind=="warning" else confirmed_window(now)))
    if not target <= now < end:
        return dict(status="skipped",reason="not due")
    identity = f"daily-price-{kind}-{target:%Y%m%dT%H%MZ}"
    path = root/"state/deliveries.json"
    prior = load_journal(path).get(identity, {})
    m = load_journal(root/"state/daily_price_manifests.json").get(identity)
    if delivery_complete(prior):
        try:
            _asset(root, m or {})
        except (RequiredInput, KeyError):
            return dict(status="skipped", reason="Delivered original is not recoverable; never replay")
        return dict(status="already-sent", identity=identity)
    # Alert from the verified snapshot made within the last ten minutes.
    # Rebuilding for normal decimal forecast drift risks missing T−1h entirely.
    # The caption always states the official snapshot time.
    if not (kind == "warning" and m and _dt(m["target_at"]) == target
            and target-10*MIN <= _dt(m["prepared_at"]) <= now
            and _dt(m["payload"]["update_at"]) == target+timedelta(hours=1)):
        result=prepare(kind,snapshot,now,root=root,renderer=renderer)
        if result["status"]!="prepared":
            return result
        m=result["manifest"]
    if kind == "warning":
        by_id = {p.get("id"):p for p in snapshot.players}
        if any(by_id.get(r["id"], {}).get("now_cost") != r["price_tenths"]
               for r in [*m["payload"]["rises"],*m["payload"]["falls"]]):
            return dict(status="skipped",reason="Prepared warning no longer matches official current prices")
    title="Price Change Watch" if kind=="warning" else "Confirmed Price Changes"
    post=NewsPost(identity=m["identity"],title=title,caption=m["caption"],gameweek=m["gameweek"],
                  source="Official FPL",source_url=SOURCE,image=_asset(root,m),telegram_document=True,
                  telegram_copy=m["caption"] if m.get("copy_version") == COPY_VERSION else _telegram_copy(kind,m["payload"]))
    path=root/"state/deliveries.json"
    if sender is None:
        from .delivery_preflight import assert_dual_destinations
        from .telegram import TelegramClient
        from .syndication import DiscordWebhookClient
        assert_dual_destinations()
        tg,dc=TelegramClient(),discord_transport(DiscordWebhookClient)
        def sender(post,path,at):
            return publish_shared(post,path,tg,dc,now_iso=at.isoformat())
    at=clock()
    if not target <= at < end:
        return dict(status="skipped",reason="dispatch window expired")
    try:
        window(kind,snapshot,at)
        if kind=="warning" and at-_dt(m["payload"]["source_updated_at"]) > timedelta(minutes=45):
            raise RequiredInput("Prepared prediction timestamp expired")
    except RequiredInput as exc:
        return dict(status="skipped",reason=str(exc))
    try:
        from .publishing_window import before_cutoff
        with before_cutoff(end):
            receipt=sender(post,path,at)
    except RuntimeError:
        receipt=load_journal(path).get(post.identity,{})
    both=all(receipt.get(flag) and str(receipt.get(mid,"")).isdigit() and int(receipt[mid])>0
             for flag,mid,_ in required_platforms())
    new_telegram = bool(receipt.get("delivered") and not prior.get("delivered")
                        and str(receipt.get("telegram_message_id","")).isdigit()
                        and int(receipt["telegram_message_id"])>0)
    return dict(status="sent" if both else "partial",identity=post.identity,receipt=receipt,
                new_telegram=new_telegram)
