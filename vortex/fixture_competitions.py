"""Supplement the official FPL clock with the existing FDR listing reader."""
from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .fixture_schedule import clock
from .syndication import save_journal

CODES = {"FAC","EFL","UCL","UEL","UEC"}
TTL = timedelta(hours=3)


def fixture_times(rows):
    """Provider lists both PL clubs in the same match; block its kickoff once."""
    times = {}
    for row in rows:
        if row.get("competition_code") not in CODES or row.get("status") not in ("scheduled","final"):
            continue
        try:
            at = clock(row["start_utc"])
        except (ValueError, KeyError, TypeError):
            continue
        provider_id = row.get("source_event_id")
        key = (row["competition_code"], str(provider_id or row["id"]), at)
        times[key] = at
    # Same kickoff appearing across both feeds is only one watch window.
    return sorted(set(times.values()))


def read(snapshot, now, state, *, fetch=None):
    path = Path(state)/"fixture_competitions.json"
    try:
        cache = json.loads(path.read_text())
        age = now-clock(cache["checked_at"])
        if timedelta(0)<=age<TTL and isinstance(cache["kickoffs"],list):
            return [clock(t) for t in cache["kickoffs"]],cache["coverage"]
    except (OSError,KeyError,ValueError,TypeError):
        pass
    teams=list(snapshot.teams.values())
    if fetch is None:
        fetch=collect
    try:
        data=fetch(teams,now)
        times=fixture_times(data.get("events",[]))
        coverage=data.get("coverage","schedule unavailable")
    except (RuntimeError,ValueError,KeyError,TypeError,OSError):
        times=[];coverage="schedule unavailable; using official PL only"
    save_journal(path,{"checked_at":now.isoformat(),"kickoffs":[t.isoformat() for t in times],
                       "coverage":coverage})
    return times,coverage


def collect(teams, now):
    """Reuse shipped FDR directory, competition and cancellation verification."""
    from .fdr_reference.config import load
    from .fdr_reference.feeds import Client
    from .fdr_reference.public_schedule import collect_public
    from .fdr_reference.schedule import validate, instant, _listing_status, _same_fixture_time
    config=load()
    schedule=config["schedule"]
    with TemporaryDirectory(prefix="fdr-posting-calendar-") as temporary:
        client=Client(Path(temporary),{**config["source"],"attempts":1,"timeout_seconds":(5,8)},now=now)
        # Prefer a validated, fresh copy of the same maintained FDR feed.
        url=os.getenv(schedule["feed_url_env"],"")
        parsed=urlsplit(url)
        primary=None
        if parsed.scheme=="https" and parsed.hostname and not (
                parsed.username or parsed.password or parsed.query):
            try:
                feed=client.feed("schedule",url,"schedule",lambda d:validate(d,teams,schedule),allow_stale=False)
                age=now-instant(feed.data["as_of_utc"])
                if not feed.stale and timedelta(0)<=age<=timedelta(hours=schedule["max_feed_age_hours"]):
                    primary=feed.data
            except (RuntimeError,ValueError,KeyError,TypeError):
                pass
        public=collect_public(client,teams,now)
        rows=[dict(e,status=_listing_status(e)) for e in (primary or {}).get("events",[])]
        withdrawals=public.get("withdrawn_events",[])+[e for e in rows if e["status"]=="withdrawn"]
        listings=[e for e in rows+public.get("events",[])
                  if e["status"] in ("scheduled","final") and
                  not any(_same_fixture_time(e,denied,teams) for denied in withdrawals)]
        return {"events":listings,"coverage":"FDR feed + ESPN listings" if primary else
                "ESPN cup/Europe listings from FDR" if listings else
                "No verified supplemental fixture found; official PL only"}
