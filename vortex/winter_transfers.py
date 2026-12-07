"""Official, event-driven winter transfer desk. No rumours or market estimates."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import json
import os
import re
from tempfile import TemporaryDirectory
from unicodedata import combining, normalize
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests

from .fpl import upcoming_deadline
from .publishing_window import allowed
from .syndication import NewsPost, load_journal, publish_shared, save_journal
from .telegram_spacing import GAP, blocked_until

UK = ZoneInfo("Europe/London")
START = datetime(2027, 1, 1, tzinfo=UK)
CLOSE = datetime(2027, 2, 1, 23, tzinfo=UK)
# Final-day late announcements can be carried to the next allowed morning.
END = datetime(2027, 2, 2, 19, tzinfo=UK)
TRACKERS = ("https://www.premierleague.com/en/transfers/2026-27/winter",
            "https://www.premierleague.com/en/transfers/2026-27/january",
            "https://www.premierleague.com/en/transfers")
API = "https://api.premierleague.com/content/premierleague/playlist/en/"
TAGS = {"transfer-in", "transfer-out", "loan-in", "loan-out"}
WAIT = timedelta(minutes=12)
MAX_BATCH = 6
EDITION = "#28"
# Club links must be direct and remain on a reviewed official host.
CLUB_HOSTS = frozenset(("arsenal.com","avfc.co.uk","afcb.co.uk","brentfordfc.com",
                       "brightonandhovealbion.com","chelseafc.com","ccfc.co.uk","cpfc.co.uk",
                       "evertonfc.com","fulhamfc.com","wearehullcity.co.uk","itfc.co.uk",
                       "leedsunited.com","liverpoolfc.com","mancity.com","manutd.com","newcastleunited.com",
                       "nottinghamforest.co.uk","safc.com","tottenhamhotspur.com","premierleague.com"))
ALIASES = {
    "afc bournemouth":"bournemouth", "manchester city":"man city", "manchester united":"man utd", "man united":"man utd",
    "newcastle":"newcastle united", "brighton":"brighton and hove albion",
    "tottenham":"tottenham hotspur", "spurs":"tottenham hotspur",
    "ipswich":"ipswich town", "hull":"hull city", "nottm forest":"nottingham forest",
}
EXPECTED_CLUBS = frozenset((
    "arsenal","aston villa","bournemouth","brentford","brighton and hove albion",
    "chelsea","coventry city","crystal palace","everton","fulham","hull city","ipswich town",
    "leeds united","liverpool","man city","man utd","newcastle united","nottingham forest",
    "sunderland","tottenham hotspur",
))
FEE = re.compile(r"\b(?:(?:for|transfer fee of|loan fee of)\s+(?:an initial\s+|a fee of\s+)?)"
                 r"([£€]\s*\d+(?:[.,]\d+)?\s*(?:million|m)\b)", re.I)
TERM = re.compile(r"\b((?:one|two|three|four|five|six|seven|[1-7])[ -]year"
                  r"(?: and (?:a half|six months))?|season.long|"
                  r"(?:until|through to)\s+(?:the end of (?:the|this) season|(?:June|July)\s+20\d{2}))\b", re.I)
PATTERN = re.compile(r'\bdata-playlist-id="(\d{5,12})"')
SPACES = re.compile(r"\s+")


def key(s):
    plain = "".join(c for c in normalize("NFKD", s.lower()) if not combining(c))
    return SPACES.sub(" ", re.sub(r"[^\w ]", " ", plain.replace("&"," and "))).strip()


def club(s):
    return ALIASES.get(key(s),key(s))


def fetch(url, *, params=None):
    response = requests.get(url, params=params, timeout=(12,15), allow_redirects=False)
    if not response.ok or response.status_code != 200 or len(response.content)>8_000_000:
        raise ValueError("Official transfer source is not available")
    return response


def playlist(pid, get=fetch):
    return get(API+str(pid),params={"detail":"DETAILED","fullObjectResponse":"true"}).json()


def find_winter(get=fetch):
    extra = os.getenv("FPL_PL_WINTER_TRACKER_URL","").strip()
    for url in ((extra,) if extra else ()) + TRACKERS:
        parts = urlsplit(url)
        if (parts.scheme,parts.netloc)!=("https","www.premierleague.com") or parts.query:
            continue
        try:
            html=get(url).text
            for pid in dict.fromkeys(PATTERN.findall(html)):
                root=playlist(pid,get)
                title=key(root.get("title",""))
                if "summer" not in title and ("winter" in title or "january" in title) and (
                        "2027" in title or "2026 27" in title):
                    return root,url
        except (ValueError,requests.RequestException):
            continue
    raise ValueError("Official January 2027 Premier League transfer playlist is not published or accessible")


def source_link(row, default):
    for entry in row.get("links") or ():
        url = urlsplit(entry.get("promoUrl") or "")
        if url.scheme=="https" and url.hostname and url.hostname.removeprefix("www.") in CLUB_HOSTS:
            if not url.username and not url.password and url.port in (None,443) and url.path not in ("","/"):
                return urlunsplit(("https",url.hostname,url.path,"",""))
    return default


class Description(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments=[]
        self.article=0
        self.p=False

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="article":
            self.article+=1
        if tag=="p" and self.article:
            self.p=True
        if tag=="meta" and attrs.get("property")=="og:description" and attrs.get("content"):
            self.fragments.append(attrs["content"])

    def handle_endtag(self,tag):
        if tag=="article" and self.article:
            self.article-=1
        if tag=="p":
            self.p=False

    def handle_data(self,data):
        if self.p:
            self.fragments.append(data)


def enrich(row,get=fetch):
    if "/transfers" in row["source"] and "premierleague.com" in row["source"]:
        return row
    try:
        article=Description()
        article.feed(get(row["source"]).text)
    except (ValueError,requests.RequestException):
        return row
    # Use only text explicitly naming this player near the deal terms.
    # Never fill fees with market value, rumours, clauses or salary figures.
    if "loan" in row["kind"].lower():
        scopes=("loan","temporary")
    else:
        scopes=("signed","signing","signs","transfer","joins","contract","deal")
    name=key(row["name"])
    for chunk in article.fragments:
        for sentence in re.split(r"(?<=[.!?])\s+",SPACES.sub(" ",chunk)):
            low=key(sentence)
            if name not in low or not any(s in low for s in scopes) or any(
                    v in low for v in ("reported","reportedly","market value","could sign","rumoured")):
                continue
            if row["kind"]!="Loan" and "free transfer" in low:
                row.update(kind="Free transfer",fee="Free transfer")
            elif row["kind"]=="Confirmed transfer" and "permanent" in low:
                row["kind"]="Permanent"
            fee=FEE.search(sentence)
            term=TERM.search(sentence)
            if fee and row["fee"]=="Not disclosed":
                row["fee"]=("Initial " if "initial" in fee[0].lower() else "")+fee[1].strip()
            if term and row["term"]=="Not disclosed":
                row["term"]=term[1].strip()
    return row


def records(root, default, since, now, get=fetch):
    if not isinstance(root.get("items"),list):
        raise ValueError("Unexpected Premier League transfer data")
    playlists=[i["response"] for i in root["items"] if i.get("response",{}).get("type")=="playlist"]
    if len(playlists)!=20 or len({p.get("id") for p in playlists})!=20:
        # Never silently conclude that there were no deals from a partial list.
        raise ValueError("Official transfer source does not yet cover all 20 clubs")
    with ThreadPoolExecutor(max_workers=5) as pool:
        sides=list(pool.map(lambda p: playlist(p["id"],get),playlists))
    names=[d["title"].split(" - ")[-1].strip() for d in sides]
    if set(map(club,names))!=EXPECTED_CLUBS:
        raise ValueError("Premier League club identity could not be verified")
    selected={}
    for team,official in zip(sides,names):
        for item in team["items"]:
            row=item.get("response") or {}
            tag=next((t["label"] for t in row.get("tags",[]) if t.get("label") in TAGS),"")
            if not tag or type(row.get("publishFrom")) is not int:
                continue
            at=datetime.fromtimestamp(row["publishFrom"]/1000,tz=UK)
            if not since<=at<=now:
                continue
            name=SPACES.sub(" ",row.get("title") or "").strip()
            other=SPACES.sub(" ",row.get("description") or "").strip().lstrip("-–— ").strip()
            if (not name or not other or len(other)>75 or len(name)>65
                    or re.search(r"[<>]",other+name) or len(key(other))<2):
                # Don't guess the counterparty or use a release without a destination.
                continue
            loan=tag.startswith("loan")
            entering=tag.endswith("-in")
            src,dst=(other,official) if entering else (official,other)
            ident=sha256(f"{key(name)}|{club(src)}|{club(dst)}|{loan}".encode()).hexdigest()[:24]
            value={"name":name,"from":src,"to":dst,"kind":"Loan" if loan else "Confirmed transfer",
                   "fee":"Not disclosed","term":"Not disclosed","source":source_link(row,default),
                   "published":at.isoformat()}
            old=selected.get(ident)
            if old is None or (old["source"]==default and value["source"]!=default):
                selected[ident]=value
    return selected


def publishing_hours(now):
    local=now.astimezone(UK)
    return START<=local<END and 8<=local.hour<19 and allowed(now)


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
         source=find_winter, load_rows=records):
    """Reserve one ordinary send only after protected lanes have had their turn."""
    if not START<=now.astimezone(UK)<END:
        return None
    clock=clock or (lambda: now)
    journal_path=Path(root)/"state"/"winter_transferdesk_2027.json"
    journal=load_journal(journal_path)
    meta=journal.get("_source",{})
    # British daytime checks follow the shared quarter-hour heartbeat; hourly
    # monitoring outside the send window keeps late transactions for morning.
    cadence=timedelta(minutes=12 if 8<=now.astimezone(UK).hour<19 else 55)
    if not meta.get("checked") or now-datetime.fromisoformat(meta["checked"])>=cadence:
        try:
            root_list,page=source()
            new=load_rows(root_list,page,max(START,now-timedelta(hours=36)),now)
            for ident,row in new.items():
                journal.setdefault(ident,{"row":row,"seen":now.isoformat()})
            journal["_source"]={"checked":now.isoformat(),"url":page}
            save_journal(journal_path,journal)
        except (requests.RequestException,TypeError,KeyError,ValueError) as exc:
            journal["_source"]={**meta,"checked":now.isoformat(),"last_error":type(exc).__name__}
            save_journal(journal_path,journal)
            print("Transfer desk: official winter feed not ready; regular posts unchanged")
    if not safe_gap(clock(),snapshot):
        return None
    transport=Path(root)/"state"/"winter_transferdesk_receipts.json"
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
        with ThreadPoolExecutor(max_workers=4) as pool:
            details=list(pool.map(enrich,(v["row"] for _,v in chosen)))
        for (_,v),row in zip(chosen,details):
            v.update(batch=batch,row=row)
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
                      media,"Premier League Transfer Centre",journal.get("_source",{}).get("url",""),
                      telegram_document=True)
        result=publish_shared(post,transport,telegram_factory(),discord_factory(),now_iso=live.isoformat())
    return {"status":"transfer-desk","at":live.isoformat(),"eastern_at":live.astimezone(ZoneInfo("America/New_York")).isoformat(),
            "queue_enumerated":False,"new_posts":int(result.get("delivered",False)),
            "next_due":{"post":"regular-queue","trigger":(live+GAP).isoformat()}}


def archive_preview(path):
    """Reproduce archived official evidence privately; never calls a transport."""
    from .fpl import collect_snapshot
    from .winter_transfer_graphic import render
    news=records(playlist(4658365), "https://www.premierleague.com/en/transfers/2026-27/summer",
                 datetime(2026,8,21,tzinfo=UK),datetime(2026,9,8,tzinfo=UK))
    choices=[]
    for name in ("chido obi","carlos baleba","ezri konsa"):
        choices.append(enrich(next(r for r in news.values() if key(r["name"])==name)))
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    # Never make the archive preview look like current breaking news.
    render(choices,path,collect_snapshot(),archived=True)
    path.with_suffix(".json").write_text(json.dumps(choices,indent=2,ensure_ascii=False))
    print(f"Verified {len(news)} official archived rows; previewed {len(choices)} including one loan")
    print(path)


if __name__=="__main__":
    import argparse
    parse=argparse.ArgumentParser(description=__doc__)
    parse.add_argument("--archive-preview",required=True)
    archive_preview(parse.parse_args().archive_preview)
