"""Fresh public ESPN listings. These observations cannot prove complete coverage."""
from __future__ import annotations

from datetime import date, timedelta, timezone

from .schedule import LEAD_IN_DAYS, _club_key, _club_lookup, instant

BASE = 'https://site.api.espn.com/apis/site/v2/sports/soccer'
COMPETITIONS = {
    'eng.fa': ('3918', 'FA_CUP', 'FAC'),
    'eng.league_cup': ('3920', 'LEAGUE_CUP', 'EFL'),
    'uefa.champions': ('775', 'EUROPE', 'UCL'),
    'uefa.europa': ('776', 'EUROPE', 'UEL'),
    'uefa.europa.conf': ('20296', 'EUROPE', 'UEC'),
}
FORWARD_DAYS = 63
LIMIT = 200
FINAL = frozenset({'STATUS_FULL_TIME', 'STATUS_FINAL', 'STATUS_FINAL_AET',
                   'STATUS_FINAL_PEN', 'STATUS_FINAL_PENALTIES'})
WITHDRAWN = frozenset({'STATUS_POSTPONED', 'STATUS_CANCELED', 'STATUS_CANCELLED',
                       'STATUS_ABANDONED', 'STATUS_SUSPENDED'})
PLACEHOLDERS = frozenset({'tbd', 'tba', 'unknown', 'unconfirmed', 'to be determined'})


def _provider_id(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0


def _directory(data, teams):
    roster = _club_lookup(teams)
    leagues = [league for sport in data['sports'] for league in sport['leagues']
               if sport.get('slug') == 'soccer' and league.get('slug') == 'eng.1' and league.get('id') == '700']
    if len(leagues) != 1 or len(teams) != 20:
        raise ValueError('Verified English Premier League team directory required')
    index = {}
    for row in leagues[0]['teams']:
        team = row['team']
        team_id = team.get('id')
        name = team.get('displayName')
        if not _provider_id(team_id) or team_id in index or not isinstance(name, str):
            raise ValueError('Invalid provider club identity')
        code = roster.get(_club_key(name))
        if code is None or code in index.values():
            raise ValueError('Provider club must match one exact FPL club')
        index[team_id] = code
    if set(index.values()) != {t['short_name'] for t in teams} or len(index) != 20:
        raise ValueError('ESPN/FPL Premier League roster mismatch')
    return index


def _validate_scoreboard(data, slug):
    league_id = COMPETITIONS[slug][0]
    leagues = data['leagues']
    events = data['events']
    if (not isinstance(leagues, list) or len(leagues) != 1
            or leagues[0].get('slug') != slug or leagues[0].get('id') != league_id
            or not isinstance(events, list) or len(events) > LIMIT):
        raise ValueError('Wrong competition identity or invalid public scoreboard')
    ids = set()
    for row in events:
        if not isinstance(row, dict) or not _provider_id(row.get('id')) or row['id'] in ids:
            raise ValueError('Malformed or duplicate public fixture identity')
        ids.add(row['id'])


def _status(event, match):
    states = (event['status']['type'], match['status']['type'])
    names = {s.get('name') for s in states}
    if names & WITHDRAWN:
        return 'withdrawn'
    if names == {'STATUS_SCHEDULED'} and all(s.get('state') == 'pre' and s.get('completed') is False for s in states):
        return 'scheduled'
    if names and None not in names and names <= FINAL and all(
            s.get('state') == 'post' and s.get('completed') is True for s in states):
        return 'final'
    return None


def _side(raw, index, names):
    team = raw['team']
    team_id, name = team['id'], team['displayName']
    if (not _provider_id(team_id) or not isinstance(name, str) or not name.strip()
            or name.strip().casefold() in PLACEHOLDERS):
        raise ValueError('Real, named opponents required')
    code = index.get(team_id)
    name_code = names.get(_club_key(name))
    if code != name_code:
        raise ValueError('Provider name conflicts with verified club identity')
    return team_id, name, code


def _club_events(row, slug, month, now, index, names, source, observed):
    matches = row['competitions']
    if not isinstance(matches, list) or len(matches) != 1:
        return []
    match = matches[0]
    if (match.get('id') != row['id'] or any(node.get(key) is False
            for node in (row, match) for key in ('dateValid', 'timeValid'))):
        return []
    stadium = match.get('neutralSite')
    if stadium is not None and type(stadium) is not bool:
        return []
    kickoff = instant(row['date'])
    if kickoff != instant(match['date']) or kickoff.strftime('%Y%m') != month:
        return []
    if not now - timedelta(days=LEAD_IN_DAYS) <= kickoff <= now + timedelta(days=FORWARD_DAYS):
        return []
    status = _status(row, match)
    if (not status or (status == 'final' and kickoff >= now)
            or (status == 'scheduled' and kickoff <= now)):
        return []
    competitors = match['competitors']
    if len(competitors) != 2 or {item.get('homeAway') for item in competitors} != {'home', 'away'}:
        return []
    sides = {item['homeAway']: _side(item, index, names) for item in competitors}
    (home_id, home, home_code), (away_id, away, away_code) = sides['home'], sides['away']
    if home_id == away_id or home_code and home_code == away_code:
        return []
    _, kind, competition = COMPETITIONS[slug]
    events = []
    for code, opponent, opp_code, venue in ((home_code, away, away_code, 'H'),
                                             (away_code, home, home_code, 'A')):
        if code is None:
            continue
        event = {
            'id': f'espn:{slug}:{row["id"]}:{code}',
            'type': kind, 'competition_code': competition, 'team_codes': [code],
            'start_utc': kickoff.isoformat(), 'opponent': opponent, 'venue': 'N' if stadium else venue,
            'venue_basis': 'provider-designated neutral venue' if stadium else 'provider-designated home/away',
            'source': source, 'source_provider': 'ESPN', 'source_event_id': row['id'],
            'retrieved_at_utc': observed, 'status': status,
        }
        if opp_code:
            event['opponent_code'] = opp_code
        events.append(event)
    return events


def _months(now):
    start = (now - timedelta(days=LEAD_IN_DAYS)).date().replace(day=1)
    end = (now + timedelta(days=FORWARD_DAYS)).date()
    while start <= end:
        yield start.strftime('%Y%m')
        year, month = start.year + (start.month == 12), start.month % 12 + 1
        start = date(year, month, 1)


def collect_public(client, teams, now):
    """Read bounded monthly scoreboards; include only matched FPL clubs."""
    if not all(hasattr(client, name) for name in ('root', 'config', 'feeds', 'errors')):
        return _collect(client, teams, now)
    from .feeds import Client

    if isinstance(client, Client):
        # Public enrichment must never inherit the forecast API's 35-second,
        # four-attempt policy across every month when this provider is down.
        scoped = Client(client.root, {**client.config, 'attempts': 1, 'timeout_seconds': (5, 8)},
                        now=client.now)
        result = _collect(scoped, teams, now)
        client.feeds.update(scoped.feeds)
        client.errors.extend(scoped.errors)
        return result
    return _collect(client, teams, now)


def _collect(client, teams, now):
    now = now.astimezone(timezone.utc)
    source_status = {}
    events, withdrawn = [], []
    try:
        directory = client.feed('schedule_espn_pl_teams', f'{BASE}/eng.1/teams',
                                'schedule', lambda data: _directory(data, teams), allow_stale=False)
        if directory.stale:
            raise ValueError('Public team directory is stale')
        index = _directory(directory.data, teams)
    except (RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return {'events': [], 'withdrawn_events': [], 'source_status': {'directory': 'unavailable'}}
    names = _club_lookup(teams)
    for slug, (_, _, competition) in COMPETITIONS.items():
        months = []
        count = 0
        for month in _months(now):
            endpoint = f'{BASE}/{slug}/scoreboard'
            params = {'dates': month, 'limit': LIMIT}
            try:
                feed = client.feed(f'schedule_espn_{slug}_{month}', endpoint, 'schedule',
                                   lambda data: _validate_scoreboard(data, slug),
                                   params=params, allow_stale=False)
                if feed.stale:
                    raise ValueError('Public scoreboard is stale')
                observed = instant(feed.as_of_utc).isoformat()
            except (RuntimeError, ValueError, KeyError, TypeError, AttributeError):
                continue
            months.append(month)
            source = f'{endpoint}?dates={month}&limit={LIMIT}'
            for row in feed.data['events']:
                try:
                    for entry in _club_events(row, slug, month, now, index, names, source, observed):
                        if getattr(feed, 'observation_id', None):
                            entry['source_observation_id'] = feed.observation_id
                        if entry['status'] == 'withdrawn':
                            withdrawn.append(entry)
                        else:
                            events.append(entry)
                            count += 1
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue  # Omit unverified identities, dates or statuses.
        source_status[competition] = {'available_months': months, 'club_entries': count}
    return {'events': events, 'withdrawn_events': withdrawn, 'source_status': source_status}
