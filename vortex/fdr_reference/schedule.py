"""Verified schedule enrichment; PL intervals never masquerade as full recovery."""
from __future__ import annotations

import os
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse


def instant(value: str) -> datetime:
    """Parse an explicitly zoned instant and normalise to UTC."""
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Schedule timestamps require a timezone')
    return result.astimezone(timezone.utc)


LEAD_IN_DAYS = 7

def validate(data: dict, teams: list[dict], config: dict) -> None:
    """Require exact official club codes, provenance and bounded coverage assertions."""
    if not isinstance(data, dict) or not isinstance(data.get('events'), list):
        raise ValueError('Invalid schedule envelope')
    instant(data['as_of_utc'])
    codes = {t['short_name'] for t in teams}
    ids = set()
    for event in data['events']:
        if event['id'] in ids or event['type'] not in config['allowed_types'] or not event.get('source'):
            raise ValueError('Invalid schedule identity, type or provenance')
        ids.add(event['id'])
        if not event.get('team_codes') or not set(event['team_codes']).issubset(codes):
            raise ValueError('Schedule club mapping must use exact FPL short_name codes')
        start = instant(event['start_utc'])
        if event.get('end_utc') and instant(event['end_utc']) < start:
            raise ValueError('Invalid schedule interval')
        if event['type'] not in ('BREAK','INTERNATIONAL') and event.get('venue') not in ('H','A','N'):
            raise ValueError('Club match requires explicit venue')
    for coverage in data.get('complete_club_coverage', []):
        if coverage['team_code'] not in codes or not coverage.get('source'):
            raise ValueError('Invalid coverage assertion')
        if instant(coverage['through_utc']) < instant(coverage['from_utc']):
            raise ValueError('Invalid coverage interval')


# Documented, quota-free Odds API event endpoints, not market requests.
EVENT_COMPETITIONS = {
    'soccer_uefa_champs_league': ('EUROPE', 'UCL'),
    'soccer_uefa_europa_league': ('EUROPE', 'UEL'),
    'soccer_uefa_europa_conference_league': ('EUROPE', 'UEC'),
    'soccer_fa_cup': ('FA_CUP', 'FAC'),
    'soccer_england_efl_cup': ('LEAGUE_CUP', 'EFL'),
}
ODDS_BASE = 'https://api.the-odds-api.com/v4/sports'
# Explicit identity aliases only. The official roster determines which clubs
# are currently eligible; never match on a substring or fuzzy similarity.
CLUB_ALIASES = {
    'arsenal': ('Arsenal FC',),
    'aston villa': ('Aston Villa FC',),
    'bournemouth': ('AFC Bournemouth', 'Bournemouth FC'),
    'brentford': ('Brentford FC',),
    'brighton': ('Brighton & Hove Albion', 'Brighton and Hove Albion', 'Brighton & Hove Albion FC'),
    'chelsea': ('Chelsea FC',),
    'coventry': ('Coventry City', 'Coventry City FC'),
    'coventry city': ('Coventry', 'Coventry City FC'),
    'crystal palace': ('Crystal Palace FC',),
    'everton': ('Everton FC',),
    'fulham': ('Fulham FC',),
    'hull': ('Hull City', 'Hull City AFC'),
    'hull city': ('Hull', 'Hull City AFC'),
    'ipswich': ('Ipswich Town', 'Ipswich Town FC'),
    'ipswich town': ('Ipswich', 'Ipswich Town FC'),
    'leeds': ('Leeds United', 'Leeds United FC'),
    'leeds united': ('Leeds', 'Leeds United FC'),
    'liverpool': ('Liverpool FC',),
    'man city': ('Manchester City', 'Manchester City FC'),
    'man utd': ('Manchester United', 'Manchester United FC', 'Man United'),
    'newcastle': ('Newcastle United', 'Newcastle United FC'),
    "nott'm forest": ('Nottingham Forest', 'Nottingham Forest FC', "Nott'm Forest"),
    'nottingham forest': ("Nott'm Forest", 'Nottingham Forest FC'),
    'spurs': ('Tottenham', 'Tottenham Hotspur', 'Tottenham Hotspur FC'),
    'sunderland': ('Sunderland AFC', 'Sunderland FC'),
    'burnley': ('Burnley FC',),
    'west ham': ('West Ham United', 'West Ham United FC'),
    'wolves': ('Wolverhampton Wanderers', 'Wolverhampton Wanderers FC'),
    'leicester': ('Leicester City', 'Leicester City FC'),
}


def _club_key(name):
    normalized = unicodedata.normalize('NFKD', name.casefold())
    return ''.join(c for c in normalized if c.isalnum())


def _club_lookup(teams):
    aliases = {}
    for team in teams:
        names = (team['name'],) + CLUB_ALIASES.get(team['name'].casefold(), ())
        for name in names:
            key = _club_key(name)
            aliases.setdefault(key, set()).add(team['short_name'])
    return {key: next(iter(codes)) for key, codes in aliases.items() if len(codes) == 1}


def _validate_events(data, sport):
    if not isinstance(data, list):
        raise ValueError('Invalid competition event list')
    ids = set()
    for row in data:
        if not isinstance(row, dict) or row.get('sport_key') != sport:
            raise ValueError('Wrong competition identity')
        if not all(isinstance(row.get(k), str) and row[k].strip()
                   for k in ('id', 'home_team', 'away_team', 'commence_time')):
            raise ValueError('Missing event identity or date')
        if row['id'] in ids or _club_key(row['home_team']) == _club_key(row['away_team']):
            raise ValueError('Duplicate or invalid event')
        instant(row['commence_time'])
        ids.add(row['id'])


def _odds_events(client, teams, now):
    """Upcoming listed events only; absence never proves a blank or rest day."""
    key = (os.getenv('ODDS_API_KEY') or os.getenv('THE_ODDS_API_KEY', '')).strip()
    if not key:
        return {'events': [], 'complete_club_coverage': [], 'source_status': {}}
    clubs = _club_lookup(teams)
    result = {'events': [], 'complete_club_coverage': [], 'source_status': {}}
    # Discover active competitions so an inactive cup is not treated as a feed failure.
    def validate_sports(data):
        if not isinstance(data, list) or not all(isinstance(r, dict)
                and isinstance(r.get('key'), str) for r in data):
            raise ValueError('Invalid sports list')
    try:
        active = client.feed('schedule_odds_sports', ODDS_BASE+'/', 'schedule',
                             validate_sports, params={'apiKey': key}, allow_stale=False)
        active_keys = {r['key'] for r in active.data} if not active.stale else set()
    except (RuntimeError, ValueError, KeyError, TypeError):
        result['source_status']['discovery'] = 'unavailable'
        return result
    for sport, (kind, competition) in EVENT_COMPETITIONS.items():
        if sport not in active_keys:
            result['source_status'][competition] = 'not listed active'
            continue
        url = f'{ODDS_BASE}/{sport}/events'
        try:
            feed = client.feed('schedule_odds_'+sport, url, 'schedule',
                               lambda data: _validate_events(data, sport),
                               params={'apiKey': key, 'dateFormat': 'iso'}, allow_stale=False)
            if feed.stale:
                raise ValueError('Stale fixture list')
        except (RuntimeError, ValueError, KeyError, TypeError):
            result['source_status'][competition] = 'unavailable'
            continue
        count = 0
        for row in feed.data:
            kickoff = instant(row['commence_time'])
            if kickoff <= now:
                continue
            h, a = row['home_team'], row['away_team']
            hc, ac = clubs.get(_club_key(h)), clubs.get(_club_key(a))
            if hc and hc == ac:
                continue
            # A separate event per club retains its own opponent and designated
            # home/away. The provider does not certify the physical venue.
            for club, opponent, oppcode, venue in ((hc,a,ac,'H'),(ac,h,hc,'A')):
                if not club:
                    continue
                event = {'id': f'odds:{sport}:{row["id"]}:{club}',
                         'type': kind, 'competition_code': competition,
                         'team_codes': [club], 'start_utc': kickoff.isoformat(),
                         'opponent': opponent, 'venue': venue,
                         'venue_basis': 'provider designated home/away; physical venue not verified',
                         'source': url, 'source_provider': 'The Odds API',
                         'retrieved_at_utc': feed.as_of_utc}
                if oppcode:
                    event['opponent_code'] = oppcode
                result['events'].append(event)
                count += 1
        result['source_status'][competition] = f'{count} club-match entries'
    return result


def collect(client, teams: list[dict], now: datetime, config: dict) -> tuple[dict, str]:
    """Prefer the configured maintained feed; otherwise collect listed cup fixtures."""
    address = os.getenv(config['feed_url_env'], '')
    empty = {'events':[], 'complete_club_coverage':[]}
    if address:
        parts = urlparse(address)
        if parts.scheme != 'https' or parts.username or parts.password or parts.query:
            return empty, 'Schedule unavailable: use an HTTPS feed without credentials in its URL'
        try:
            feed = client.feed('schedule', address, 'schedule', lambda d: validate(d, teams, config))
            age = (now - instant(feed.data['as_of_utc'])).total_seconds()/3600
            if not feed.stale and 0 <= age <= config['max_feed_age_hours']:
                return feed.data, 'Verified supplemental schedule; coverage varies by club and date'
        except (RuntimeError, ValueError, KeyError, TypeError):
            pass
    supplemental = _odds_events(client, teams, now)
    supplemental['as_of_utc'] = now.isoformat()
    validate(supplemental, teams, config)
    count = len(supplemental['events'])
    if count:
        return supplemental, f'Listed cup/European fixtures: {count} club entries; coverage incomplete'
    return supplemental, 'PL-only: no fresh supplemental fixtures available; coverage incomplete'


def recent_listings(supplement: dict, previous: list, teams: list[dict], now: datetime, config: dict) -> tuple[dict, int]:
    """Recover recently listed cup kickoffs without restoring withdrawn upcoming fixtures."""
    fresh = list(supplement.get('events', []))
    if not isinstance(previous, list):
        return supplement, 0
    ids = {e['id'] for e in fresh}

    def fingerprint(e):
        return (e['type'], str(e.get('competition_code') or '').upper(),
                tuple(sorted(e['team_codes'])), instant(e['start_utc']).date(),
                _club_key(str(e.get('opponent') or '')))

    fingerprints = {fingerprint(e) for e in fresh}
    added = 0
    for event in previous:
        try:
            validate({'as_of_utc':now.isoformat(), 'events':[event]}, teams, config)
            start = instant(event['start_utc'])
            if (event['type'] in ('BREAK','INTERNATIONAL') or
                not now - timedelta(days=LEAD_IN_DAYS) <= start <= now or
                event['id'] in ids or fingerprint(event) in fingerprints):
                continue
            fresh.append({**event, 'retained_listing': True})
            ids.add(event['id'])
            fingerprints.add(fingerprint(event))
            added += 1
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return {**supplement, 'events':fresh}, added


def remember_listings(supplement: dict, now: datetime) -> list[dict]:
    """Keep a bounded schedule handoff for the next run, not a completed-results archive."""
    return [e for e in supplement.get('events', []) if e['type'] not in ('BREAK','INTERNATIONAL')
            and now - timedelta(days=LEAD_IN_DAYS) <= instant(e['start_utc']) <= now + timedelta(days=14)]


def enrich(rows: list[dict], fixtures: list[dict], teams: list[dict], supplemental: dict, config: dict) -> list[dict]:
    """Kickoff-to-kickoff fractional days; only exact club matches alter club rest.

    National-team matches are annotations: they never reset an entire club's rest.
    Unknown kickoff before a fixture makes its PL interval unknown. Less than 72 h
    is a congestion flag, not an inferred probability that a player will rotate.
    """
    by_code = {t['id']:t['short_name'] for t in teams}
    for row in rows:
        row.update(rest_days=None, rest_basis='unknown', short_rest=False, schedule_events=[])
        if not row.get('kickoff'):
            continue
        kickoff = instant(row['kickoff']);code=by_code[row['team_id']]
        relevant = [e for e in supplemental.get('events',[]) if code in e['team_codes']]
        club_matches = [e for e in relevant if e['type'] not in ('INTERNATIONAL','BREAK') and instant(e['start_utc']) < kickoff]
        prior = [f for f in fixtures if row['team_id'] in (f['team_h'],f['team_a']) and f.get('kickoff_time') and instant(f['kickoff_time']) < kickoff]
        previous = max((instant(f['kickoff_time']) for f in prior),default=None)
        if club_matches:
            previous = max([instant(e['start_utc']) for e in club_matches] + ([previous] if previous else []))
        # An undated outstanding fixture may precede this match; do not fabricate rest.
        uncertain = any(not f.get('kickoff_time') and not f.get('finished') and row['team_id'] in (f['team_h'],f['team_a']) and f['id'] != row['fixture_id'] for f in fixtures)
        if previous and not uncertain:
            row['rest_days'] = (kickoff-previous).total_seconds()/86400
            complete = any(c['team_code']==code and instant(c['from_utc']) <= previous and instant(c['through_utc']) >= kickoff for c in supplemental.get('complete_club_coverage',[]))
            row['rest_basis'] = 'all club competitions' if complete else 'PL + known club games; incomplete' if club_matches else 'PL-only; other games unknown'
            row['short_rest'] = row['rest_days'] < config['short_rest_days']
        lower = previous or kickoff
        row['schedule_events'] = [e for e in relevant if instant(e['start_utc']) <= kickoff and instant(e.get('end_utc') or e['start_utc']) >= lower]
    return rows
