"""Availability-time contracts and immutable source observations.

An event date is never evidence that its data was available before a forecast.
Legacy reconstructed rows remain usable as explicitly uncertified diagnostics.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

TIME_FIELDS = ('source_as_of_utc', 'fetched_at_utc', 'available_at_utc')
FORBIDDEN = {'xp', 'ep_this'}


def instant(value: str | datetime) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Point-in-time timestamps require an explicit timezone')
    return value.astimezone(timezone.utc)


def stamp(value):
    return instant(value).isoformat()


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def sha(value: bytes):
    return hashlib.sha256(value).hexdigest()


def public_source(url):
    """Never persist request params, credentials or fragments in observation metadata."""
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname:
        raise ValueError('HTTPS source required')
    return urlunsplit(('https',parts.hostname+(':'+str(parts.port) if parts.port else ''),parts.path,'',''))


def validate_timing(record):
    try:
        fetched = instant(record['fetched_at_utc'])
        available = instant(record['available_at_utc'])
    except (KeyError,TypeError) as error:
        raise ValueError('Missing source observation timestamps') from error
    source = record.get('source_as_of_utc')
    if available < fetched or (source is not None and instant(source) > fetched):
        raise ValueError('Invalid availability/source/fetch chronology')
    return available


def asof_rows(records, as_of, keys, fields):
    """Latest known revision per key; reject malformed/tied conflicting evidence.

    This selects observations, not outcomes. A future scheduled kickoff can be a
    known feature, but an observation fetched after the cutoff cannot be used.
    """
    cutoff = instant(as_of)
    if any(f.lower() in FORBIDDEN for f in fields):
        raise ValueError('Post-gameweek xP/ep_this are forbidden forecasting features')
    chosen = {}
    for row in records:
        available = validate_timing(row)
        if available > cutoff:
            continue
        key = tuple(row[k] for k in keys)
        old = chosen.get(key)
        if old and available == validate_timing(old) and canonical(old) != canonical(row):
            raise ValueError('Conflicting revisions at identical availability time')
        if old is None or available > validate_timing(old):
            chosen[key] = row
    return [{**{k:row[k] for k in keys}, **{f:row[f] for f in fields},
             **{f:row.get(f) for f in TIME_FIELDS}} for row in chosen.values()]


def select_features(records, source_id, as_of, keys, fields):
    """Apply the versioned field whitelist as well as the availability-time join."""
    registry = json.loads(Path(__file__).with_name('feature_timing.json').read_text())
    allowed = registry['sources'][source_id]['fields']
    if not set(fields).issubset(allowed):
        raise ValueError('Feature not registered for this source')
    return asof_rows(records,as_of,keys,fields)


def membership_at(records, player_uid, as_of, effective_at):
    """Bitemporal team membership; an old open-ended row cannot undo a correction."""
    known = asof_rows(records,as_of,('player_uid','valid_from'),('team_uid','valid_to'))
    when = instant(effective_at)
    if any(r['valid_to'] is not None and instant(r['valid_to']) <= instant(r['valid_from']) for r in known):
        raise ValueError('Invalid historical membership interval')
    hits = [r for r in known if r['player_uid']==player_uid and instant(r['valid_from']) <= when
            and (r['valid_to'] is None or when < instant(r['valid_to']))]
    if len(hits)>1:
        raise ValueError('Overlapping historical player-team memberships')
    return hits[0] if hits else None


def training_rows(records, cutoff, *, strict=False):
    """Never use a future revision; missing availability is not silently certified."""
    rows = list(records)
    timed = [any(k in r for k in TIME_FIELDS) for r in rows]
    if any(timed) or strict:
        if not all(timed):
            raise ValueError('Mixed or missing historical availability metadata')
        fields = set().union(*(set(r) for r in rows))-set(TIME_FIELDS)-{'id'} if rows else set()
        return asof_rows(rows,cutoff,('id',),sorted(fields))
    return rows


def replay_bootstrap(boot):
    """Pinned incumbent needs only a status column to build EMPTY injury tables.

    Excluding every actual player field removes current injuries, prices,
    memberships, minutes and roles. 'a' is a neutral exclusion marker, not a
    historical availability assertion or a fabricated player observation.
    """
    return {**boot,'elements':[{'status':'a'} for _ in boot['elements']]}


def safe_match_frame(raw, cutoff, *, strict=False, completion_hours=0):
    """Select match versions by availability before applying the legacy event filter."""
    import pandas as pd
    if strict or any(k in raw.columns for k in TIME_FIELDS):
        rows = raw.to_dict('records')
        identity = ('season','match_date','team_id','opponent_id','venue')
        fields = sorted(set(raw.columns)-set(identity)-set(TIME_FIELDS))
        selected = asof_rows(rows,cutoff,identity,fields)
        raw = pd.DataFrame(selected,columns=raw.columns)
    return raw.loc[pd.to_datetime(raw.match_date,utc=True)+timedelta(hours=completion_hours) < instant(cutoff)].copy()


class Snapshots:
    """Content-addressed blobs and receipts, with no delete/update operation."""
    def __init__(self, root):
        self.root = Path(root)

    @staticmethod
    def _write(path, data):
        path.parent.mkdir(parents=True,exist_ok=True)
        try:
            with path.open('xb') as handle:
                handle.write(data)
        except FileExistsError:
            if path.read_bytes()!=data:
                raise ValueError('Immutable observation corrupted') from None

    def record(self, name, data, source, fetched_at, available_at, source_as_of=None,
               availability_evidence='observed_fetch'):
        raw = canonical(data)
        receipt = {'schema_version':1,'name':name,'payload_sha256':sha(raw),'source':public_source(source),
                   'source_as_of_utc':stamp(source_as_of) if source_as_of is not None else None,
                   'fetched_at_utc':stamp(fetched_at),'available_at_utc':stamp(available_at),
                   'availability_evidence':availability_evidence}
        validate_timing(receipt)
        encoded = canonical(receipt)
        receipt_id = sha(encoded)
        self._write(self.root/'objects'/(sha(raw)+'.json'),raw)
        self._write(self.root/'observations'/(receipt_id+'.json'),encoded)
        return {**receipt,'receipt_id':receipt_id}

    def receipt(self, receipt_id):
        if not isinstance(receipt_id,str) or len(receipt_id)!=64 or any(c not in '0123456789abcdef' for c in receipt_id):
            raise ValueError('Invalid observation identity')
        raw = (self.root/'observations'/(receipt_id+'.json')).read_bytes()
        if sha(raw)!=receipt_id:
            raise ValueError('Observation receipt checksum mismatch')
        return json.loads(raw)

    def read(self, receipt):
        expected = receipt['payload_sha256']
        if len(expected)!=64 or any(c not in '0123456789abcdef' for c in expected):
            raise ValueError('Invalid snapshot checksum')
        raw = (self.root/'objects'/(expected+'.json')).read_bytes()
        if sha(raw)!=expected:
            raise ValueError('Observation payload checksum mismatch')
        return json.loads(raw)

    def latest(self, name, cutoff):
        candidates = []
        for path in sorted((self.root/'observations').glob('*.json')):
            raw = path.read_bytes()
            if sha(raw)!=path.stem:
                raise ValueError('Observation receipt checksum mismatch')
            row = json.loads(raw)
            if row['name']==name and validate_timing(row)<=instant(cutoff):
                candidates.append(row)
        selected = asof_rows(candidates,cutoff,('name',),('payload_sha256','source','availability_evidence'))
        return self.read(selected[0]) if selected else None


def archive_feeds(client, as_of):
    """Check actual information time before the existing live archive is accepted."""
    cutoff = instant(as_of)
    receipts = {name:feed.receipt() for name,feed in client.feeds.items()}
    if any(validate_timing(r)>cutoff for r in receipts.values()):
        raise ValueError('Feed observed after the forecast information time')
    return receipts
