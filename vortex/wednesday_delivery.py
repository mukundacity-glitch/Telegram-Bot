"""Three live-evidence 8K boards using the serialized Wednesday due queue."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .fpl import upcoming_deadline
from .graphic_numbers import updated_label
from .publishing_window import allowed, assert_allowed
from .schedule import weekly_board_due
from .syndication import NewsPost, load_journal, publish_shared, save_journal
from .telegram_spacing import DeliveryDeferred, GAP
from .wednesday_slots import ET, MODULES, active
from .thursday_slots import THURSDAY_MODULES, active as thursday_active

from .friday_slots import FRIDAY_MODULES, eligible as friday_eligible

from .sunday_slots import SUNDAY_MODULES, active as sunday_active

ALL_MODULES = {**MODULES, **THURSDAY_MODULES, **FRIDAY_MODULES, **SUNDAY_MODULES}
PORTRAIT_EDITION = "thu-ball-box"

SIZE = (7680, 4320)
LIMIT = 8_000_000
MAX_AGE = timedelta(hours=2)
LEGACY = {"wed-most-sold": "sell", "wed-team-desk": "team-decision-desk"}


def check(clock, snapshot, key):
    appropriate_day = (friday_eligible(key,clock) if key in FRIDAY_MODULES
                       else sunday_active(clock) if key in SUNDAY_MODULES
                       else thursday_active(clock) if key in THURSDAY_MODULES else active(clock))
    from .fixture_dispatch import active_for
    if not (appropriate_day or active_for(key,clock)) or not allowed(clock) or not weekly_board_due(key, clock):
        raise ValueError("Board has no eligible Eastern send window")
    deadline = upcoming_deadline(snapshot)
    if deadline is None or clock >= deadline:
        raise ValueError("Do not replay a Wednesday board after its gameweek deadline")
    if key == "fri-transfer-radar":
        deadline -= timedelta(hours=1)
        if clock >= deadline:
            raise ValueError("Transfer Radar deadline buffer elapsed")
    age = clock - snapshot.fetched_at
    if not timedelta(seconds=-2) <= age <= MAX_AGE:
        raise ValueError("Refresh the Wednesday FPL snapshot before delivery")
    from .daily_price_schedule import phase, enabled
    if enabled() and (opportunity := phase(snapshot,clock)) and opportunity[0] in ("reserve","warning-prepare","warning"):
        # Keep the independent warning exact even when a board render runs long.
        target = opportunity[1]
        if opportunity[0] == "reserve":
            target += timedelta(minutes=10)
        elif opportunity[0] == "warning":
            target -= timedelta(minutes=1)
        raise DeliveryDeferred(target + GAP)
    return deadline


def finalize(path, label, expected_size=SIZE):
    """Visibly stamp the approved stable number at the board masthead."""
    from .press_graphic import font
    with Image.open(path) as src:
        if src.size != expected_size or src.format != "PNG":
            raise ValueError("Wednesday boards must be real 8K UHD PNGs")
        canvas = src.convert("RGB")
        previous = src.info.get("vortex_graphic_number")
        color_profile = src.info.get("icc_profile")
    if previous != label:
        draw = ImageDraw.Draw(canvas)
        if previous:
            raise ValueError("Wednesday board includes an incorrect permanent number")
        draw.rounded_rectangle((6970,330,7420,470),radius=50,fill="#112547",outline="#66E3FF",width=5)
        draw.text((7195,394),label,font=font(83,True),fill="white",anchor="mm")
    meta = PngInfo()
    meta.add_text("vortex_graphic_number",label)
    if color_profile is not None:
        canvas.info["icc_profile"] = color_profile
    canvas.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size > LIMIT:
        canvas.quantize(colors=256,dither=Image.Dither.NONE).save(path, format="PNG", optimize=True,pnginfo=meta)
    if not 500 <= path.stat().st_size <= LIMIT:
        raise ValueError("Wednesday graphic exceeds dual-platform upload limit")
    with Image.open(path) as photo:
        photo.verify()


def publish(key, snapshot, now, *, journal, assets, telegram=None, discord=None, preview=False,
            audit=None, build=None, render=None, clock=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    identity = f"{now.astimezone(ET).date()}:{key}"
    label = updated_label(key)
    receipts = {} if preview else load_journal(journal)
    receipt = receipts.get(identity,{})
    if not preview:
        check(now,snapshot,key)
        if telegram is None or discord is None:
            raise ValueError("Both Telegram and Discord destinations are required")
        if receipt.get("delivered") and receipt.get("discord_delivered"):
            return 0
        if key in LEGACY:
            old = f"{now.astimezone(ET).date()}:{LEGACY[key]}"
            related = [r for k,r in receipts.items() if k == old or k.startswith(old+":")]
            if any(r.get("delivered") or r.get("telegram_send_pending") for r in related):
                print("Same-day legacy equivalent already sent or pending; no duplicate")
                return 0
            if key == "wed-team-desk":
                prior_editions = load_journal(Path(journal).with_name("autonomous_editions.json"))
                previous = prior_editions.get(f"{now.astimezone(ET).date()}:cutover:team-decision-desk",{})
                if previous.get("status") in ("delivered","already-delivered") or previous.get("telegram_message_ids"):
                    print("Same-day former Decision Desk already sent; no duplicate")
                    return 0
    assets = Path(assets)
    output = assets/f"{identity.replace(':','-')}{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("wednesday_prepared.json")
    prepared = {} if preview else load_journal(manifest)
    stored = prepared.get(identity)
    inflight = any(receipt.get(flag) for flag in (
        "delivered","discord_delivered","telegram_send_pending","discord_send_pending"))
    if inflight:
        if (not stored or stored["gw"] != snapshot.gameweek() or not output.is_file()
                or stored["sha256"] != sha256(output.read_bytes()).hexdigest()
                or now - datetime.fromisoformat(stored["built_at"]) > MAX_AGE):
            raise ValueError("Old/uncertain Wednesday delivery needs original media and reconciliation")
    else:
        if build is None or render is None:
            from .friday_slots import GW15_SPOTLIGHT_DATE
            if key == "fri-transfer-radar" or (key == "fri-fh-spotlight"
                    and now.astimezone(ET).date() > GW15_SPOTLIGHT_DATE):
                from functools import partial
                from . import friday_decisions as module
                build = build or partial(module.build_for, key)
            else:
                module = import_module(f".{ALL_MODULES[key]}", __package__)
                build = build or getattr(module, "delivery_board", module.build)
            render = render or module.render
        board = build(snapshot,now)
        from .fixture_dispatch import active_for
        if not preview and active_for(key,now):
            from .fixture_briefing import enrich
            board = enrich(key,board,snapshot,now)
        base_caption = board["caption"].strip()
        caption = base_caption if re.match(re.escape(label)+r"(?![0-9])",base_caption) else f"{label} • {base_caption}"
        if not 3 <= len(re.findall(r"(?<!\w)#[A-Za-z]\w*",caption)) <= 6 or len(caption) > 1024:
            raise ValueError("Wednesday caption does not meet Telegram bounds")
        semantic = sha256(json.dumps(board["facts"],sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()
        if not preview and any(k != identity and k.endswith(":"+key) and r.get("semantic")==semantic
                               and receipts.get(k,{}).get("delivered") for k,r in prepared.items()):
            print("No fresh Wednesday facts; no duplicate")
            return 0
        assets.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=assets) as directory:
            source = Path(directory)/output.name
            render(board,snapshot,source)
            finalize(source,label,(4320,7680) if key == PORTRAIT_EDITION else SIZE)
            digest = sha256(source.read_bytes()).hexdigest()
            source.replace(output)
        stored = {"gw":snapshot.gameweek(),"caption":caption,"title":board["title"],"sha256":digest,
                  "semantic":semantic,"built_at":now.isoformat()}
        if not preview:
            prepared[identity]=stored
            save_journal(manifest,prepared)
    if preview:
        print(output)
        return output
    live = clock()
    deadline = check(live,snapshot,key)
    assert_allowed(live)
    # Also use the protected-release transport cutoff when that sibling PR is live.
    from . import publishing_window
    cutoff = getattr(publishing_window,"before_cutoff",None)
    with cutoff(deadline) if cutoff else nullcontext():
        if audit is not None:
            audit["generated"] = not inflight
        result = publish_shared(NewsPost(identity,stored["title"],stored["caption"],stored["gw"],output,
                               source="Official FPL",telegram_document=True),
                                journal,telegram,discord,now_iso=live.isoformat())
    if not result.get("delivered") or not result.get("discord_delivered"):
        raise RuntimeError("Wednesday board needs both platform receipts")
    return 0


def main():
    import argparse
    from .fpl import collect_snapshot
    parser=argparse.ArgumentParser()
    parser.add_argument("--preview",choices=ALL_MODULES,required=True)
    parser.add_argument("--output-dir",type=Path,default=Path("output/wednesday"))
    args=parser.parse_args()
    snap=collect_snapshot()
    publish(args.preview,snap,datetime.now(timezone.utc),journal=args.output_dir/"unused.json",
            assets=args.output_dir,preview=True)


if __name__ == "__main__":
    main()
