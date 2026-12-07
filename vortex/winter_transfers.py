"""Event-driven Premier League transfer desk. FotMob Confirmed, no rumours."""
from datetime import datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import json
import re
from tempfile import TemporaryDirectory
from unicodedata import combining, normalize
from zoneinfo import ZoneInfo

import requests

from .fpl import upcoming_deadline
from .publishing_window import allowed
from .syndication import NewsPost, load_journal, publish_shared, save_journal
from .telegram_spacing import GAP, blocked_until

UK = ZoneInfo("Europe/London")
FOTMOB = "https://www.fotmob.com/leagues/47/transfers/premier-league/players"
MAX_STALE = timedelta(hours=36)
WAIT = timedelta(minutes=12)
MAX_BATCH = 6
from .graphic_numbers import updated_label
EDITION = updated_label("confirmed-transfer-desk")
ALIASES = {
    "afc bournemouth":"bournemouth", "manchester city":"man city", "manchester united":"man utd", "man united":"man utd",
    "newcastle":"newcastle united", "brighton":"brighton and hove albion",
    "tottenham":"tottenham hotspur", "spurs":"tottenham hotspur",
    "ipswich":"ipswich town", "hull":"hull city", "nottm forest":"nottingham forest",
}
SPACES = re.compile(r"\s+")


def key(s):
    plain = "".join(c for c in normalize("NFKD", s.lower()) if not combining(c))
    return SPACES.sub(" ", re.sub(r"[^\w ]", " ", plain.replace("&"," and "))).strip()


def club(s):
    return ALIASES.get(key(s),key(s))


def fetch(url):
    response = requests.get(url, timeout=(12,15), allow_redirects=False)
    if not response.ok or response.status_code != 200 or len(response.content)>8_000_000:
        raise ValueError("Official transfer source is not available")
    return response


class NextData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.fragments = []

    def handle_starttag(self, tag, attrs):
        if tag=="script" and dict(attrs).get("id")=="__NEXT_DATA__":
            self.inside=True

    def handle_endtag(self, tag):
        if tag=="script":
            self.inside=False

    def handle_data(self, data):
        if self.inside:
            self.fragments.append(data)


def fotmob_payload(text):
    parser=NextData()
    parser.feed(text)
    payload=json.loads("".join(parser.fragments))["props"]["pageProps"]
    if payload.get("details",{}).get("id")!=47:
        raise ValueError("FotMob result is not the English Premier League")
    return payload


def _fot_date(value):
    if not isinstance(value,str):
        raise ValueError("No dated FotMob transaction")
    stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("No timezone on FotMob transaction")
    return stamp


def fotmob_rows(payload, since, now):
    """Consume FotMob's public Confirmed league dataset, not rumours or market values."""
    details=payload.get("details",{})
    tables=payload.get("table") or []
    transfer=payload.get("transfers") or {}
    if details.get("id")!=47 or transfer.get("type")!="league" or not isinstance(transfer.get("data"),list):
        raise ValueError("FotMob does not expose the Confirmed Premier League transfer list")
    league=next((t["data"] for t in tables if t.get("data",{}).get("leagueId")==47),{})
    clubs={int(r["id"]) for r in league.get("table",{}).get("all",[])}
    if len(clubs)!=20:
        raise ValueError("FotMob Premier League season membership is incomplete")
    season=details.get("selectedSeason")
    if not isinstance(season,str) or not re.fullmatch(r"20\d\d/20\d\d",season):
        raise ValueError("Missing FotMob transfer season")
    selected={}
    for r in transfer["data"]:
        if (not isinstance(r,dict) or r.get("contractExtension") is True
                or r.get("isRumour") is True or r.get("isRumor") is True
                or r.get("isConfirmed") is False
                or str(r.get("status","")).lower() in {"rumour","rumor","pending","unconfirmed"}):
            continue
        typ=(r.get("transferType") or {}).get("localizationKey")
        if typ not in ("on_loan","contract"):
            continue
        frm,to=r.get("fromClubId"),r.get("toClubId")
        pid=r.get("playerId")
        if (any(type(n) is not int or n<=0 for n in (frm,to,pid)) or frm==to
                or not ({frm,to}&clubs)):
            continue
        try:
            announced=_fot_date(r.get("transferDate"))
        except (ValueError,TypeError):
            continue
        if not since<=announced<=now:
            continue
        name,src,dst=(SPACES.sub(" ",r.get(k) or "").strip()
                      for k in ("name","fromClubFullName","toClubFullName"))
        if (not (name and src and dst) or len(name)>65 or max(len(src),len(dst))>75
                or re.search(r"[<>]",name+src+dst)):
            continue
        loan=typ=="on_loan"
        fee_data=r.get("fee") or {}
        fee_kind=fee_data.get("localizedFeeText")
        fee_amount=fee_data.get("value")
        free=not loan and fee_kind=="transfer_type_free_transfer"
        fee="Not disclosed"
        if free:
            fee="Free transfer"
        elif (fee_kind=="transfer_fee" and type(fee_amount) is int and fee_amount>0
              and r.get("amountEuroEstimated") is None and fee_data.get("isEstimate") is not True):
            fee="€"+f"{fee_amount:,}"
        try:
            end=_fot_date(r.get("toDate"))
            if end<=announced or end-announced>timedelta(days=365*12):
                raise ValueError("Unexpected FotMob term")
            term=f"Through {end:%b %Y}"
        except (ValueError,TypeError):
            term="Not disclosed"
        # Effective date + route keeps the transaction stable across season
        # page rollover, while allowing a later distinct deal on the same route.
        try:
            effective=_fot_date(r.get("fromDate")).date()
        except (ValueError,TypeError):
            effective=announced.astimezone(UK).date()
        ident=sha256(f"fm47|{effective}|{pid}|{frm}|{to}|{loan}".encode()).hexdigest()[:24]
        value={"name":name,"from":src,"to":dst,
               "kind":"Loan" if loan else "Free transfer" if free else "Permanent",
               "fee":fee,"term":term,"source":FOTMOB,"provider":"FotMob",
               "position":(r.get("position") or {}).get("label"),
               "published":announced.isoformat()}
        selected.setdefault(ident,value)
    return selected


def get_fotmob(get=fetch):
    return fotmob_payload(get(FOTMOB).text),FOTMOB


def fotmob_load(root, page, since, now):
    return fotmob_rows(root,since,now)


def polling_interval(now):
    uk=now.astimezone(UK)
    # Season months speed up discovery, not a hard permission gate; confirmed
    # early agreements and late announcements can also be reported all year.
    busy=uk.month in (1,2,6,7,8,9)
    if 8<=uk.hour<19:
        return timedelta(minutes=12 if busy else 55)
    return timedelta(minutes=55 if busy else 170)

def publishing_hours(now):
    from .fixture_dispatch import live_enabled
    if live_enabled(now):
        from .fixture_schedule import EAST, OPEN, CLOSE
        return OPEN <= now.astimezone(EAST).time() <= CLOSE and allowed(now)
    local=now.astimezone(UK)
    return 8<=local.hour<19 and allowed(now)


def safe_gap(now,snapshot):
    deadline=upcoming_deadline(snapshot)
    # Guard the two protected pre-deadline editions and their transport gap.
    return publishing_hours(now) and not blocked_until(now) and (
        deadline is None or not timedelta(0)<deadline-now<=timedelta(hours=2,minutes=15))


def caption(rows):
    first=rows[0]
    lead=f"{first['name']} moves from {first['from']} to {first['to']}."
    if first["kind"]=="Loan":
        lead=lead[:-1]+" on loan."
    middle=(f" {len(rows)} confirmed Premier League deals in this update." if len(rows)>1 else "")
    return (f"{EDITION} • Confirmed Transfer Desk 📝 {lead}{middle}\n"
            "Which move matters most for your FPL plans? Follow @FPLVORTEXM for updates.\n"
            "#FPL #PremierLeague #TransferNews")


def tick(snapshot, now, root, telegram_factory, discord_factory, *, clock=None,
         source=get_fotmob, load_rows=fotmob_load):
    """Reserve one ordinary send only after protected lanes have had their turn."""
    clock=clock or (lambda: now)
    journal_path=Path(root)/"state"/"transferdesk_confirmed.json"
    journal=load_journal(journal_path)
    meta=journal.get("_source",{})
    # Higher window-season polling catches breaking deals; overnight
    # discovery keeps late transactions ready for the next allowed morning.
    cadence=polling_interval(now)
    if not meta.get("checked") or now-datetime.fromisoformat(meta["checked"])>=cadence:
        try:
            root_list,page=source()
            new=load_rows(root_list,page,now-MAX_STALE,now)
            for ident,row in new.items():
                journal.setdefault(ident,{"row":row,"seen":now.isoformat()})
            journal["_source"]={"checked":now.isoformat(),"url":page}
            save_journal(journal_path,journal)
        except (requests.RequestException,TypeError,KeyError,ValueError) as exc:
            journal["_source"]={**meta,"checked":now.isoformat(),"last_error":type(exc).__name__}
            save_journal(journal_path,journal)
            print("Transfer desk: FotMob Confirmed feed not ready; regular posts unchanged")
    if not safe_gap(clock(),snapshot):
        return None
    transport=Path(root)/"state"/"transferdesk_receipts.json"
    receipts=load_journal(transport)
    # Authoritative per-destination deduplication lives in publish_shared. A
    # previously frozen batch cannot change contents after a partial send.
    chosen=[]
    first_seen=None
    for ident, val in sorted((pair for pair in journal.items() if not pair[0].startswith("_")),
                             key=lambda pair: pair[1]["seen"]):
        batch=val.get("batch")
        if not batch and now-datetime.fromisoformat(val["row"]["published"])>timedelta(hours=48):
            continue
        if batch:
            prior=receipts.get(batch,{})
            if prior.get("delivered") and prior.get("discord_delivered"):
                continue
            if prior.get("telegram_send_pending") or prior.get("discord_send_pending"):
                continue  # operator must reconcile; never replay uncertain sends
            chosen=[(k,v) for k,v in journal.items() if v.get("batch")==batch]
            break
        seen=datetime.fromisoformat(val["seen"])
        if first_seen is None and now-seen>=WAIT:
            first_seen=seen
        if first_seen is not None and seen<=first_seen+timedelta(minutes=20):
            chosen.append((ident,val))
            if len(chosen)==MAX_BATCH:
                break
    if not chosen:
        return None
    chosen.sort(key=lambda pair:(pair[1]["seen"],pair[0]))
    batch=chosen[0][1].get("batch") or ("transfer-desk:"+sha256(
        "|".join(k for k,v in chosen).encode()).hexdigest()[:24])
    # Freeze the article-derived text and immutable set before sending.
    if not chosen[0][1].get("batch"):
        for _,v in chosen:
            v["batch"]=batch
        save_journal(journal_path,journal)
    rows=[v["row"] for _,v in chosen]
    from .winter_transfer_graphic import render
    with TemporaryDirectory(prefix="winter-transfer-news-") as folder:
        media=render(rows,Path(folder)/"confirmed-transfers.png",snapshot)
        live=clock()
        if not safe_gap(live,snapshot):
            return None
        digest=sha256(media.read_bytes()).hexdigest()
        if any(v.get("image_sha") for _,v in chosen) and any(
                v.get("image_sha")!=digest for _,v in chosen):
            raise ValueError("Frozen transfer media changed; refusing mismatched retry")
        for _,v in chosen:
            v["image_sha"]=digest
        save_journal(journal_path,journal)
        post=NewsPost(batch,"Confirmed Transfer Desk",caption(rows),snapshot.gameweek(),
                      media,"FotMob Confirmed",FOTMOB,
                      telegram_document=True)
        result=publish_shared(post,transport,telegram_factory(),discord_factory(),now_iso=live.isoformat())
    return {"status":"transfer-desk","at":live.isoformat(),"eastern_at":live.astimezone(ZoneInfo("America/New_York")).isoformat(),
            "queue_enumerated":False,"new_posts":int(result.get("delivered",False)),
            "next_due":{"post":"regular-queue","trigger":(live+GAP).isoformat()}}


def archive_preview(path):
    """Read-only render of documented FotMob rows, never calls a transport."""
    from .fpl import collect_snapshot
    from .winter_transfer_graphic import render
    root,_=get_fotmob()
    # Retrospective QA intentionally bypasses only the production age window.
    news=fotmob_rows(root,datetime(2026,1,1,tzinfo=UK),datetime.now(UK))
    rows=sorted(news.values(),key=lambda r:r["published"],reverse=True)
    picks=[next(r for r in rows if r["kind"]==kind)
           for kind in ("Loan","Free transfer","Permanent") if any(x["kind"]==kind for x in rows)]
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    render(picks,path,collect_snapshot(),archived=True)
    print(f"Read {len(news)} FotMob Confirmed moves, rendered {len(picks)}")
    print(path)


if __name__=="__main__":
    import argparse
    parse=argparse.ArgumentParser(description=__doc__)
    parse.add_argument("--archive-preview",required=True)
    archive_preview(parse.parse_args().archive_preview)
