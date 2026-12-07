"""Validated, cached external reads with rate limiting and sanitized failures."""
from __future__ import annotations

import hashlib
import json
import time
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

from .temporal import Snapshots, instant, stamp, validate_timing, canonical, sha, public_source


@dataclass
class Feed:
    """A payload retains its real retrieval time when a stale fallback is used."""
    data: Any
    as_of_utc: str
    stale: bool
    source: str
    source_as_of_utc: str | None = None
    fetched_at_utc: str | None = None
    available_at_utc: str | None = None
    availability_evidence: str = 'legacy_retrieval_unverified'
    payload_sha256: str | None = None
    observation_id: str | None = None

    def receipt(self):
        result = {'source_as_of_utc':self.source_as_of_utc,
                  'fetched_at_utc':self.fetched_at_utc or self.as_of_utc,
                  'available_at_utc':self.available_at_utc or self.as_of_utc,
                  'availability_evidence':self.availability_evidence,'stale':self.stale,
                  'payload_sha256':self.payload_sha256,'observation_id':self.observation_id}
        for field in ('source_as_of_utc','fetched_at_utc','available_at_utc'):
            if result[field] is not None:
                result[field] = stamp(result[field])
        validate_timing(result)
        return result


class Client:
    """Single-process courtesy limiter; callers supply schema validation before caching."""

    def __init__(self, directory: Path, config: dict, now: datetime | None = None):
        self.root, self.config = directory, config
        directory.mkdir(parents=True, exist_ok=True)
        self.now = now or datetime.now(timezone.utc)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "FPL-VORTEX-FDR/1.0 (12-hour analytics)"
        self.last_call = 0.0
        self.lock = threading.Lock()
        self.feeds: dict[str, Feed] = {}
        self.errors: list[str] = []
        self.snapshots = Snapshots(directory/'history')

    def request(self, url: str, *, params: dict | None = None, binary: bool = False) -> Any:
        """Retry transient failures and respect Retry-After; never log URLs containing keys."""
        safe = urlsplit(url).netloc + urlsplit(url).path
        for attempt in range(self.config["attempts"]):
            with self.lock:
                time.sleep(max(0, self.config["request_interval_seconds"] - (time.monotonic() - self.last_call)))
                self.last_call = time.monotonic()
            try:
                response = self.session.get(url, params=params, timeout=self.config["timeout_seconds"])
                if response.status_code in (429, 500, 502, 503, 504):
                    delay = self.config["backoff_seconds"] * 2 ** attempt
                    retry = response.headers.get("Retry-After")
                    if retry:
                        try:
                            delay = max(delay, float(retry))
                        except ValueError:
                            delay = max(delay, (parsedate_to_datetime(retry) - datetime.now(timezone.utc)).total_seconds())
                    if attempt + 1 < self.config["attempts"]:
                        time.sleep(max(0, delay))
                        continue
                response.raise_for_status()
                return response.content if binary else response.json()
            except (requests.RequestException, ValueError):
                if attempt + 1 == self.config["attempts"] or ("response" in locals() and 400 <= response.status_code < 500 and response.status_code != 429):
                    raise RuntimeError(f"Feed unavailable: {safe}") from None
                time.sleep(self.config["backoff_seconds"] * 2 ** attempt)
        raise RuntimeError(f"Feed unavailable: {safe}")

    def feed(self, name: str, url: str, kind: str, validate: Callable, *, params: dict | None = None, allow_stale: bool = True) -> Feed:
        """Keep the last good cache on HTTP errors, malformed JSON or invalid schemas."""
        path = self.root / (hashlib.sha256(name.encode()).hexdigest() + ".json")
        cached = None
        try:
            cached = json.loads(path.read_text())
            validate(cached["data"])
            age = (self.now - datetime.fromisoformat(cached["as_of_utc"])).total_seconds()
            if not 0 <= age:
                cached = None
            elif age <= self.config["ttl_seconds"][kind]:
                result = self._from_cache(cached,False,url)
                return self._observe(name,result,path)
        except (OSError, ValueError, KeyError, TypeError):
            cached = None
        try:
            if cached:
                # Establish legacy first-observed time BEFORE fetching a newer version.
                previous = self._from_cache(cached,False,url)
                self._observe(name,previous,path)
                cached = {'data':previous.data,'as_of_utc':previous.as_of_utc,
                          **{k:v for k,v in previous.receipt().items() if k!='stale'}}
            data = self.request(url, params=params)
            validate(data)
            observed = datetime.now(timezone.utc).isoformat()
            result = Feed(data,observed,False,url,fetched_at_utc=observed,
                          available_at_utc=observed,availability_evidence='observed_fetch')
        except (RuntimeError, ValueError, KeyError, TypeError):
            self.errors.append(f"{name}: live payload unavailable or invalid")
            if not cached or not allow_stale or age > self.config["max_stale_seconds"]:
                raise RuntimeError(f"No usable last-good payload for {name}") from None
            result = self._from_cache(cached,True,url)
        return self._observe(name,result,path)

    def _observe(self, name, feed, path):
        if feed.observation_id:
            recorded = self.snapshots.receipt(feed.observation_id)
            expected = {'name':name,'source':public_source(feed.source),'payload_sha256':sha(canonical(feed.data)),
                        **{k:v for k,v in feed.receipt().items() if k not in ('stale','observation_id','payload_sha256')}}
            if any(recorded.get(k)!=v for k,v in expected.items()):
                raise ValueError('Cached timing/payload differs from immutable observation')
        # A legacy retrieval time is NOT proof of when this code first observed it.
        if feed.available_at_utc is None:
            feed.fetched_at_utc = feed.as_of_utc
            feed.available_at_utc = stamp(max(datetime.now(timezone.utc),instant(self.now),instant(feed.as_of_utc)))
            feed.availability_evidence = 'legacy_cache_first_observed_now'
        receipt = self.snapshots.record(name,feed.data,feed.source,feed.fetched_at_utc,
                                        feed.available_at_utc,feed.source_as_of_utc,
                                        feed.availability_evidence)
        feed.payload_sha256 = receipt['payload_sha256']
        feed.observation_id = receipt['receipt_id']
        # Preserve as_of_utc for every existing TTL/model consumer.
        cached = {'data':feed.data,'as_of_utc':feed.as_of_utc,
                  **{k:v for k,v in feed.receipt().items() if k!='stale'}}
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(cached))
        tmp.replace(path)
        self.feeds[name] = feed
        return feed

    @staticmethod
    def _from_cache(cached, stale, url):
        if cached.get('payload_sha256') and sha(canonical(cached['data']))!=cached['payload_sha256']:
            raise ValueError('Cached observation checksum mismatch')
        if not cached.get('observation_id'):
            cached = {**cached,'available_at_utc':None}
        return Feed(cached['data'],cached['as_of_utc'],stale,url,
                    **{k:cached[k] for k in ('source_as_of_utc','fetched_at_utc','available_at_utc','availability_evidence','payload_sha256','observation_id') if k in cached})

    def get(self, url: str, required: bool = True, **_: Any) -> Any:
        """Compatibility interface for the checksum-pinned VORTEX source adapter."""
        return self.request(url)


def bootstrap(payload: Any) -> None:
    """Reject incomplete club/event/player identities before replacing a cache."""
    for key in ("teams", "events", "elements"):
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list) or not payload[key]:
            raise ValueError(f"Invalid bootstrap {key}")
        ids = [int(row["id"]) for row in payload[key]]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Duplicate bootstrap {key}")
    for event in payload["events"]:
        instant(event["deadline_time"])


def fixtures(payload: Any) -> None:
    """Validate fixture identity, results, event assignments and dates."""
    if not isinstance(payload, list) or not payload:
        raise ValueError("Empty fixture list")
    ids = set()
    for row in payload:
        fid = int(row["id"])
        if fid in ids or int(row["team_h"]) == int(row["team_a"]):
            raise ValueError("Duplicate or invalid fixture")
        ids.add(fid)
        if row.get("event") is not None and int(row["event"]) < 1:
            raise ValueError("Invalid event")
        if row.get("finished") and any(row.get(k) is None for k in ("team_h_score", "team_a_score")):
            raise ValueError("Finished fixture without a result")
        if row.get("kickoff_time"):
            instant(row["kickoff_time"])
