"""Build one #1 All Competitions board; never publish or read Drive here."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import which

from PIL import Image, PngImagePlugin

from .graphic_numbers import updated_label
from .publishing_window import ZONE
from .fdr_reference import assets, render, views
from .fdr_reference.config import load
from .fdr_reference.schedule import instant

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(__file__).resolve().parents[1] / "state/sunday_fdr_recent.json"
TITLE = "ALL COMPETITIONS INTELLIGENCE"
HASHTAGS = "#FPL #FantasyPremierLeague #FPLCommunity"
X_LINK = "https://x.com/FPLVORTEXM"
SIZE = (7680, 4320)
MAX_BYTES = 19_000_000


def number() -> str:
    # Keep the historical slot identity and show the new edition label.
    return updated_label("elite")


def caption(weeks: list[int], *, supplemental: bool = True) -> str:
    if not weeks:
        raise ValueError("No active FPL gameweeks for the weekly board")
    window = f"GW{weeks[0]}" if len(weeks) == 1 else f"GW{weeks[0]}–{weeks[-1]}"
    scope = "league and listed cup matches" if supplemental else "fixture grid and its coverage note"
    return (
        f"{number()} • Planning your next FPL transfer? Check the {scope} for {window} before you commit. "
        "Zoom in for fixture difficulty, projected goals, clean-sheet odds and short turnarounds between listed matches.\n\n"
        f"Follow @FPLVORTEXM on X for the next update: {X_LINK}\n\n{HASHTAGS}"
    )


def _valid_caption(text: str) -> bool:
    return bool(text and len(text) <= 1024 and X_LINK in text
                and re.findall(r"(?<!\w)#[A-Za-z][\w]*", text) == HASHTAGS.split())


def caption_from_png(path: Path) -> str:
    """Recover the caption for the same verified image on a partial send."""
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("FDR image exceeds delivery size limit")
    with Image.open(path) as img:
        text = img.info.get("vortex_caption")
        if (img.format != "PNG" or img.info.get("vortex_graphic_number") != number()
                or img.size != SIZE
                or not isinstance(text, str) or not _valid_caption(text)):
            raise ValueError("Invalid numbered All Competitions image or caption")
        img.verify()
    return text


def _artwork(client, cache: Path, teams: list[dict], config: dict) -> dict:
    cache.mkdir(parents=True, exist_ok=True)
    name = config["background_template_name"]
    path = cache / name
    if not path.is_file():
        # The Telegram repo contains the identical approved FPL-FDR master.
        # Never depend on the other repository's runtime or copy a dated board.
        data = (ROOT / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != config["background_template_sha256"]:
            raise ValueError("Approved FDR template checksum mismatch")
        path.write_bytes(data)
    artwork = assets.load(client, cache, teams, config)
    if set(artwork["badges"]) != {str(team["id"]) for team in teams}:
        raise ValueError("Hold All Competitions FDR until all 20 official club crests are verified")
    return artwork


def _upcoming_weeks(payload, weeks, at):
    """#1 planning display only: official deadlines, not the unfinished-GW flag."""
    upcoming = {e["id"] for e in payload["events"]
                if not e.get("finished") and instant(e["deadline_time"]) > at}
    return [week for week in weeks if week in upcoming]


def _capture(payload, weeks, artwork, config, target: Path, *, calendar_weeks):
    from playwright.sync_api import sync_playwright
    width, height = config["full_season_width"], config["full_season_height"]
    if (width, height) != SIZE:
        raise ValueError("The approved reference must render on its native 8K canvas")
    if len(payload["teams"]) != 20 or len({r["id"] for r in payload["teams"]}) != 20:
        raise ValueError("All Competitions board must contain all 20 distinct clubs")
    with sync_playwright() as playwright:
        options = {"headless": True, "args": ["--no-sandbox"]}
        # Hosted Actions runners already ship Chrome. Prefer it when the
        # optional Playwright browser download was not performed for this pass.
        executable = os.getenv("FPL_FDR_CHROMIUM") or (
            None if Path(playwright.chromium.executable_path).is_file() else
            next((p for name in ("google-chrome", "chromium", "chromium-browser")
                  if (p := which(name))), None))
        if executable:
            options["executable_path"] = executable
        with playwright.chromium.launch(**options) as browser:
            tab = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            tab.set_content(render.page(payload, weeks, artwork, config, kind="calendar",
                capture=True, title=TITLE, width=width, height=height, edition=number(),
                calendar_weeks=calendar_weeks), wait_until="load")
            tab.evaluate("document.fonts.ready")
            overflow = tab.evaluate("""() => [...document.querySelectorAll(
                '.sheet,.scroll,.team,.fixture,.number,.day-card,header>div,.legend,.context'
            )].filter(e => e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2)
              .map(e => e.tagName + '.' + e.className).slice(0, 5)""")
            if overflow or tab.locator("tbody tr[data-team]").count() != 20:
                raise ValueError("All Competitions board failed overflow or club coverage checks")
            if (tab.locator("tbody tr[data-team] th.team img").count() != 20
                    or tab.locator("tbody tr[data-team] td img").count() != 0
                    or not tab.locator("tbody tr[data-team] th.team img").evaluate_all(
                        "(images) => images.every(img => img.complete && img.naturalWidth > 0)")):
                raise ValueError("Official club crests are required in the first column only")
            headings = tab.locator("thead th[scope=col]").all_text_contents()
            shown_weeks = {int(w) for heading in headings for w in re.findall(r"GW([0-9]+)", heading)}
            if not shown_weeks <= set(weeks):
                raise ValueError("Historical Premier League gameweek leaked into #1 FDR")
            print(f"1/32 FDR display: GW{weeks[0]}–{weeks[-1]}; dated GW headers {sorted(shown_weeks)}", flush=True)
            tab.screenshot(path=str(target), animations="disabled")


def encode_delivery(master: Path, target: Path, text: str) -> None:
    if not _valid_caption(text):
        raise ValueError("FDR caption must fit Telegram and include exactly three approved hashtags")
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("vortex_graphic_number", number())
    metadata.add_text("vortex_caption", text)
    with Image.open(master) as source:
        if source.size != SIZE:
            raise ValueError("Expected native 8K All Competitions artwork")
        # Re-encode only to store the caption and number. Recipients get the
        # original pixel dimensions using Telegram sendDocument and Discord.
        source.save(target, format="PNG", pnginfo=metadata, optimize=True)
    if target.stat().st_size > MAX_BYTES:
        raise ValueError("The original 8K board exceeds the shared attachment cap")


def generate(output: Path, *, preview: bool = False, payload_override: Path | None = None) -> str:
    from .fdr_reference.weekly import build
    if payload_override is not None and not preview:
        raise ValueError("Saved data can only be used for a local preview")
    output.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(STATE.read_text()) if STATE.is_file() else {}
    with TemporaryDirectory(prefix="weekly-fdr-", dir=output.parent) as work:
        root = Path(work)
        if payload_override is None:
            payload, client, config, new_state = build(root / "work", root / "cache", previous)
        else:
            from .fdr_reference.feeds import Client
            settings = load()
            payload = json.loads(payload_override.read_text())
            client = Client(root / "feeds", settings["source"])
            config, new_state = settings["presentation"], {}
        calendar_weeks = views.definitions(payload, config)[2]["weeks"]
        at = (instant(payload.get("generated_at_utc") or payload["as_of_utc"])
              if payload_override is not None else datetime.now(timezone.utc))
        weeks = _upcoming_weeks(payload, calendar_weeks, at)
        listed = len(payload.get("supplemental_schedule", {}).get("events", ()))
        text = caption(weeks, supplemental=listed > 0)
        print(f"All Competitions data: {len(payload['teams'])} clubs; {listed} supplemental club fixtures", flush=True)
        artwork = _artwork(client, root / "assets", payload["teams"], config)
        _capture(payload, weeks, artwork, config, root / "master.png", calendar_weeks=calendar_weeks)
        ready = root / "all-competitions.png"
        encode_delivery(root / "master.png", ready, text)
        if caption_from_png(ready) != text:
            raise ValueError("The outgoing FDR caption could not be verified")
        ready.replace(output)
        if not preview:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            future = STATE.with_suffix(".tmp")
            future.write_text(json.dumps(new_state, sort_keys=True, indent=2) + "\n")
            future.replace(STATE)
    return text


def needs_runtime(now=None) -> bool:
    local = (now or datetime.now(timezone.utc)).astimezone(ZONE)
    from .schedule import weekly_board_due
    from .fixture_dispatch import live_enabled, select
    if live_enabled(local):
        from .bot import STATE as BOT_STATE, read_state
        from .fpl import collect_snapshot
        from .queue_retry import retry_source
        from .telegram_spacing import blocked_until
        if blocked_until(local):
            return False
        try:
            source=retry_source(collect_snapshot)
            live=datetime.now(timezone.utc) if now is None else local
            row,_,_=select(source,live,BOT_STATE,
                           checks=read_state(BOT_STATE/"fixture_dispatch_attempts.json"),
                           advance=True)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError):
            return False
        return bool(row and row[3]=="elite")
    if not weekly_board_due("elite", local):
        return False
    from .bot import STATE as BOT_STATE, read_state
    prefix = f"{local.date()}:elite"
    rows = [v for k, v in read_state(BOT_STATE / "deliveries.json").items()
            if k == prefix or k.startswith(prefix + ":")]
    return not any(r.get("delivered") and r.get("discord_delivered") for r in rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", type=Path, help="Generate one photo; no network writes")
    mode.add_argument("--needs-runtime", action="store_true")
    parser.add_argument("--saved-source", type=Path, help="Optional saved forecast for layout QA only")
    args = parser.parse_args()
    if args.needs_runtime:
        raise SystemExit(0 if needs_runtime() else 1)
    print(generate(args.preview, preview=True, payload_override=args.saved_source))
