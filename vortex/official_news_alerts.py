"""Telegram-only official FPL availability news, subordinate to the existing queue."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import re

from PIL import Image, ImageDraw, ImageOps

from .publishing_window import ZONE, allowed, before_cutoff, publishing_date
from .syndication import NewsPost, load_journal, publish_shared
from .telegram_copy import character_count

SOURCE = "https://fantasy.premierleague.com/"
TAGS = "#FPL #FPLTeamNews #FantasyPremierLeague"
PREFIX = "official-fpl-news:"
FRESH = timedelta(hours=12)
BUFFER = timedelta(minutes=65)
STATUSES = {
    "d": ("DOUBTFUL", "is flagged as doubtful", "Check team news before buying or starting."),
    "i": ("INJURED", "is flagged as injured", "Check your bench cover before making transfers."),
    "s": ("SUSPENDED", "is flagged as suspended", "Plan bench cover before the deadline."),
    "u": ("UNAVAILABLE", "is flagged as unavailable", "Check availability before making transfers."),
    "a": ("AVAILABLE", "is marked available", "Check team selection before starting."),
}


def stamp(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def clean_name(value, limit):
    value = " ".join(str(value or "").split())
    return value if 0 < len(value) <= limit and all(
        char.isalpha() or char in " .-'’" for char in value
    ) else ""


def copy_for(name, club, status, gw):
    _, fact, advice = STATUSES[status]
    text = f"GW{gw} TEAM NEWS | {name} ({club}) {fact} by official FPL. {advice}\n{SOURCE}\n{TAGS}"
    if character_count(text) > 280 or sum(1 if ord(c)<128 else 2 for c in text)>280:
        raise ValueError("News copy exceeds conservative X limit")
    return text


def candidates(snapshot, now, journal):
    if not timedelta(0) <= now-snapshot.fetched_at <= timedelta(minutes=20):
        return []
    gw = snapshot.gameweek()
    if type(gw) is not int or not 1 <= gw <= 38:
        return []
    results = []
    for player in snapshot.players:
        pid, status = player.get("id"), player.get("status")
        added = stamp(player.get("news_added"))
        if type(pid) is not int or pid <= 0 or status not in STATUSES or added is None:
            continue
        if not timedelta(0) <= now-added <= FRESH:
            continue
        news = str(player.get("news") or "").strip()
        if not news or (status == "a" and not re.search(r"\b(?:available|fit|returned|back in training)\b", news, re.I)):
            continue
        name = clean_name(player.get("web_name"), 36)
        club = clean_name(snapshot.teams.get(player.get("team"), {}).get("name"), 30)
        if not name or not club:
            continue
        identity = f"{PREFIX}{pid}:{status}:{int(added.timestamp())}"
        if identity in journal:
            continue
        prior = [(stamp(row.get("telegram_delivered_at")), key) for key,row in journal.items()
                 if key.startswith(f"{PREFIX}{pid}:") and row.get("delivered")]
        latest = max((item for item in prior if item[0]), default=None)
        if latest and latest[1].startswith(f"{PREFIX}{pid}:{status}:") and now-latest[0] < timedelta(hours=48):
            continue
        try:
            caption = copy_for(name, club, status, gw)
        except ValueError:
            continue
        results.append((added, identity, player, name, club, status, caption))
    return sorted(results, key=lambda row: (row[0], row[1]), reverse=True)


def safe_slot(report, now, deadline, cooldown):
    local = now.astimezone(ZONE)
    if not allowed(now) or not (20*60+15 <= local.hour*60+local.minute < 23*60):
        return False
    if cooldown or deadline is None or deadline-now < timedelta(hours=3):
        return False
    if report.get("status") != "no-new-verified-content" or not report.get("queue_enumerated"):
        return False
    if any(report.get(k) for k in ("new_posts","posts_due","posts_failed","posts_retry_pending",
                                  "queue_items_unprocessed","source_error")):
        return False
    trigger = stamp((report.get("next_due") or {}).get("trigger"))
    return trigger is not None and trigger-now > BUFFER


def render(snapshot, player, name, club, status, target):
    from .brand_footer import MASTER, verify_exact_master
    from .minimal_theme import background, social_footer, face, CYAN, INK, GOLD
    from .official_player_media import OfficialPlayerMedia
    verify_exact_master()
    with Image.open(MASTER) as master:
        canvas = background(master, "official-fpl-news", size=(1920,1080))
    draw = ImageDraw.Draw(canvas)
    def line(x,y,value,size,width,color=INK):
        while size > 24 and draw.textlength(value,font=face(size)) > width:
            size -= 1
        if draw.textlength(value,font=face(size)) > width:
            raise ValueError("News text exceeds template")
        draw.text((x,y),value,font=face(size),fill=color,anchor="lt")
    line(420,30,"FPL NEWS DESK",48,950,CYAN)
    draw.rounded_rectangle((80,170,1840,950),radius=36,fill="#111d42",outline=CYAN,width=4)
    label, _, advice = STATUSES[status]
    line(130,225,f"GW{snapshot.gameweek()} | {label}",65,1190,GOLD)
    line(130,360,name,88,1170)
    line(130,490,club,46,1170)
    line(130,640,"FPL TAKEAWAY",38,1170,CYAN)
    line(130,715,advice,40,1170)
    media = OfficialPlayerMedia().get(snapshot.photo_code(player),snapshot.team_code(player))
    if media:
        for graphic, bounds in zip(media, ((1360,380,1780,860),(1480,210,1670,370))):
            pic = ImageOps.contain(graphic.convert("RGBA"),(bounds[2]-bounds[0],bounds[3]-bounds[1]))
            canvas.paste(pic,(bounds[0]+(bounds[2]-bounds[0]-pic.width)//2,
                              bounds[1]+(bounds[3]-bounds[1]-pic.height)//2),pic)
    social_footer(canvas)
    canvas.save(target,format="PNG",optimize=True)
    with Image.open(target) as check:
        if check.size != (1920,1080) or check.format != "PNG":
            raise ValueError("Invalid original news graphic")
        check.verify()


def tick(snapshot, now, report, root, *, clock, cooldown, telegram_factory, renderer=render):
    from .fpl import upcoming_deadline
    deadline = upcoming_deadline(snapshot)
    if not safe_slot(report,now,deadline,cooldown(now)):
        return None
    root = Path(root)
    receipts = root/"state"/"news_deliveries.json"
    journal = load_journal(receipts)
    day = publishing_date(now)
    for key,row in journal.items():
        if not key.startswith(PREFIX):
            continue
        if row.get("telegram_send_pending") or (row.get("telegram_photo_message_id") and not row.get("delivered")):
            return None
        delivered = stamp(row.get("telegram_delivered_at"))
        if row.get("delivered") and delivered and publishing_date(delivered)==day:
            return None
    available = candidates(snapshot,now,journal)
    if not available:
        return None
    added,identity,player,name,club,status,caption = available[0]
    folder = root/"outbox"/"assets"
    folder.mkdir(parents=True,exist_ok=True)
    target = folder/(identity.replace(":","_")+".png")
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)/"news.png"
        renderer(snapshot,player,name,club,status,path)
        path.replace(target)
    live = clock()
    if not safe_slot(report,live,deadline,cooldown(live)) or live-added>FRESH:
        return None
    bot = telegram_factory()
    bot.verify_destination()
    live = clock()
    if not safe_slot(report,live,deadline,cooldown(live)) or live-added>FRESH:
        return None
    cutoff = stamp(report["next_due"]["trigger"])-BUFFER
    local = live.astimezone(ZONE)
    cutoff = min(cutoff,local.replace(hour=23,minute=0,second=0,microsecond=0),deadline-timedelta(hours=3))
    post = NewsPost(identity, f"{name} | {STATUSES[status][0]}", caption,
                    snapshot.gameweek(), image=target, source="Official FPL",
                    source_url=SOURCE, telegram_copy=caption)
    with before_cutoff(cutoff):
        row = publish_shared(post,receipts,bot,None,send_discord=False,now_iso=live.isoformat())
    if not row.get("delivered") or not row.get("telegram_message_id"):
        raise RuntimeError("News delivery has no confirmed Telegram receipt")
    return {"status":"official-news-published","identity":identity,"new_posts":1,
            "telegram_message_id":row["telegram_message_id"]}
