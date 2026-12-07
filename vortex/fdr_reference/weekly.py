"""Reference FDR data computation, with only the weekly Telegram calendar output."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import availability, baseline_audit, calendar, odds, schedule as schedule_data
from .backtest import run as backtest
from .config import load
from .feeds import Client, bootstrap as validate_bootstrap, fixtures as validate_fixtures
from .normalise import matches
from .probabilities import band, calibrated, score_matrix, summary
from .source import collect, module
from .strength import fit


def season_of(boot: dict) -> str:
    """Use official deadlines, never the calendar year of the refresh host."""
    year = min(int(event['deadline_time'][:4]) for event in boot['events'])
    return f'{year}-{str(year + 1)[-2:]}'


def forecasts(boot, fixtures, base, state, calibration, report, evaluated, market, available, config, now, source_stamp):
    """Keep all quantities coherent after availability, market and CS calibration."""
    teams = {t['id']: t for t in boot['teams']}
    base = {r['fixture_id']: r for r in base}
    old = {r['fixture_id']: r for r in evaluated}
    season = season_of(boot)
    future_events = [e['id'] for e in boot['events'] if datetime.fromisoformat(e['deadline_time'].replace('Z', '+00:00')) > now]
    upcoming = min(future_events) if future_events else None
    rows, ledger = [], {}
    for fixture in fixtures:
        if fixture.get('event') is None:
            continue
        fid, gw, home, away = fixture['id'], fixture['event'], fixture['team_h'], fixture['team_a']
        weight, news_applied, market_status = 0., False, 'unavailable'
        if fixture.get('finished'):
            record = old.get(fid)
            if not record:
                raise ValueError(f'Missing historical replay for fixture {fid}')
            prefix = 'new_' if report['selected'] == 'challenger' else 'base_'
            values = {k[len(prefix):]: v for k,v in record.items() if k.startswith(prefix)}
            stamp, status = record['cutoff'], 'reconstructed historical forecast'
        else:
            if report['selected'] == 'challenger':
                rates, rho = state.rates(home, away), state.rho
            else:
                current = base.get(fid)
                if current is None:
                    raise ValueError(f'Current VORTEX output missing fixture {fid}')
                rates = np.array([current['model_lambda_home'], current['model_lambda_away']])
                rho = 0.
            if gw == upcoming:
                h, a = available[home], available[away]
                rates *= [h['attack_multiplier'] * a['defence_multiplier'], a['attack_multiplier'] * h['defence_multiplier']]
                news_applied = True
            matrix = score_matrix(*rates, rho, config['probability'])
            if report['selected'] == 'challenger':
                matrix = calibrated(matrix, calibration, config['probability'])
            if fid in market:
                fitted, loss = odds.fit_rates(market[fid], rates, config['probability'], config['market'])
                market_status = 'fit rejected' if fitted is None else 'fresh h2h+totals'
                if fitted is not None:
                    weight = odds.weight(min(state.counts.get(home, 0), state.counts.get(away, 0)), config['market'])
                    # Mix joint probabilities, padding score grids without changing the mass.
                    market_matrix = score_matrix(*fitted, 0., config['probability'])
                    size = max(len(matrix), len(market_matrix))
                    matrix = (1 - weight) * np.pad(matrix, ((0,size-len(matrix)),)*2) + weight * np.pad(market_matrix, ((0,size-len(market_matrix)),)*2)
            values = summary(matrix)
            stamp, status = source_stamp, 'current research forecast'
            ledger[str(fid)] = {'as_of_utc': now.isoformat(), 'prediction': values, 'model_version': config['model_version'], 'market_weight': weight}
        for side, other, tid, oid, venue in (('home','away',home,away,'H'),('away','home',away,home,'A')):
            attack = band(values[side+'_xg'], config['probability']['attack_thresholds'])
            defence = band(values[side+'_cs'], config['probability']['defence_thresholds'])
            row = {'key': f'{season}:{fid}:{tid}', 'season': season, 'fixture_id': fid, 'gameweek': gw,
                   'team_id': tid, 'team': teams[tid]['name'], 'opponent_id': oid, 'opponent': teams[oid]['short_name'], 'venue': venue,
                   'kickoff': fixture.get('kickoff_time'), 'attack_fdr': attack, 'defence_fdr': defence, 'overall_fdr': (attack+defence)/2,
                   'projected_goals': values[side+'_xg'], 'projected_goals_against': values[other+'_xg'], 'cs_probability': values[side+'_cs'],
                   'win_probability': values[side+'_win'], 'draw_probability': values['draw'], 'loss_probability': values[other+'_win'],
                   'expected_league_points': values[side+'_expected_points'], 'market_weight': weight, 'market_status': market_status,
                   'availability_applied': news_applied, 'status': status, 'as_of_utc': stamp, 'generated_at_utc': now.isoformat(),
                   'model_version': config['model_version'], 'source': 'Official FPL + VORTEX verified archive' + (' + market' if weight else ''),
                   'finished': bool(fixture.get('finished')), 'started': bool(fixture.get('started')),
                   'actual_goals_for': fixture.get('team_h_score' if venue == 'H' else 'team_a_score'),
                   'actual_goals_against': fixture.get('team_a_score' if venue == 'H' else 'team_h_score'),
                   'market_as_of_utc': market.get(fid,{}).get('as_of_utc') if weight else None,
                   'official_fdr': fixture.get('team_h_difficulty' if venue == 'H' else 'team_a_difficulty'),
                   'uncertainty_status': 'No validated credible interval for retained incumbent',
                   'rest_status': 'Not applied: complete all-competition rest feed unavailable', 'travel_status': 'not available'}
            if not 0 <= row['cs_probability'] <= 1 or abs(row['win_probability'] + row['draw_probability'] + row['loss_probability'] - 1) > config['probability']['epsilon']:
                raise ValueError('Forecast probability contract violated')
            rows.append(row)
    return rows, ledger


def build(output: Path, cache: Path, previous: dict):
    config = load()
    output.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    generated_at = now.isoformat()
    client = Client(cache/'feeds', config['source'], now)
    def stage(name):
        print(f'FPL-FDR: {name}', flush=True)
    warnings = []
    base_url = config['source']['fpl_base']
    boot_feed = client.feed('bootstrap', base_url+'bootstrap-static/', 'bootstrap', validate_bootstrap)
    fixtures_feed = client.feed('fixtures', base_url+'fixtures/', 'fixtures', validate_fixtures)
    try:
        news_feed = client.feed('player_news', base_url+'bootstrap-static/', 'news', validate_bootstrap)
    except RuntimeError:
        news_feed = replace(boot_feed,stale=True)
        client.feeds['player_news'] = news_feed
        warnings.append('Player-news refresh unavailable; last-good bootstrap availability retained and marked stale')
    boot, fixture_rows = dict(boot_feed.data), fixtures_feed.data
    boot['elements'] = news_feed.data['elements']
    source_stamp = min(f.as_of_utc for f in (boot_feed, fixtures_feed, news_feed))
    validate_bootstrap(boot)
    validate_fixtures(fixture_rows)
    teams, events = {t['id'] for t in boot['teams']}, {e['id'] for e in boot['events']}
    if any(f['team_h'] not in teams or f['team_a'] not in teams or (f.get('event') is not None and f['event'] not in events) for f in fixture_rows):
        raise ValueError('Fixtures and bootstrap disagree on club or event identities')
    season = season_of(boot)
    previous = previous if previous.get('season') == season else {}
    inputs = cache/season
    inputs.mkdir(exist_ok=True)
    model = module(client, inputs, config['source'])
    stage('Verify VORTEX source and match coverage')
    base, raw = collect(model, client, boot, fixture_rows, inputs, now)
    training = matches(model.PHASE1_FPL_CORE_ROOT, model, boot)
    replay_dir = inputs/'replay'
    stage('Replay baseline and evaluate challenger without future matches')
    baseline = baseline_audit.run(boot, fixture_rows, model, raw, replay_dir, completion_hours=config['strength']['completion_buffer_hours'])
    report, calibration = backtest(baseline, training, boot, config, output)
    evaluated = json.loads((output/'backtest_predictions.json').read_text())
    # The reference permits a challenger only after verified paired production
    # evidence. This independent non-Drive edition has no such promotion evidence.
    report['selected'] = 'baseline'
    state = fit(training, now, sorted(teams), config['strength'], f'{int(season[:4])}-{int(season[:4])+1}')
    summaries = {}
    stage('Read availability and fresh market data')
    for player in boot['elements']:
        if player.get('status') == 'a' or int(player.get('minutes') or 0) < config['availability']['minimum_minutes']:
            continue
        try:
            def valid_summary(data):
                if not isinstance(data.get('history'),list):
                    raise ValueError('Invalid player summary')
            feed = client.feed(f"element-{player['id']}", config['source']['fpl_base']+f"element-summary/{player['id']}/", 'history', valid_summary)
            if not feed.stale:
                summaries[player['id']] = feed.data
        except (RuntimeError, ValueError):
            warnings.append(f"Player {player['id']} summary unavailable; season-minute fallback")
    available = availability.estimate(boot, summaries, config['availability'])
    market, market_status = {}, 'Market unavailable; model-only forecasts'
    try:
        market, market_status = odds.collect(client, boot, fixture_rows, now, config['market'], model._vx_norm_team_name)
    except RuntimeError:
        market_status = 'Market unavailable; model-only forecasts'
    if not market:
        warnings.append(market_status)
    rows, _ = forecasts(boot, fixture_rows, base, state, calibration, report, evaluated, market, available, config, now, source_stamp)
    for row in rows:
        row['generated_at_utc'] = generated_at
    supplement, schedule_status = schedule_data.collect(client, boot['teams'], now, config['schedule'])
    supplement, retained = schedule_data.recent_listings(
        supplement, previous.get('recent_competition_listings', []), boot['teams'], now, config['schedule'])
    if retained:
        schedule_status += f' · {retained} recent listed club kickoffs retained'
    rows = schedule_data.enrich(rows, fixture_rows, boot['teams'], supplement, config['schedule'])
    schedule = calendar.build(boot['teams'], boot['events'], fixture_rows, previous, source_stamp)
    payload = {'season':season, 'model_version':config['model_version'],
               'as_of_utc':source_stamp, 'generated_at_utc':generated_at,
               'execution_mode':'live', 'teams':boot['teams'], 'events':boot['events'],
               'gameweeks':sorted(events), 'rows':rows, 'calendar':schedule,
               'schedule_status':schedule_status, 'supplemental_schedule':supplement,
               'odds_updated_utc':min((r['as_of_utc'] for r in market.values()), default=None),
               'stale':any(f.stale for f in client.feeds.values()), 'warnings':warnings+client.errors}
    if client.feeds['bootstrap'].stale or client.feeds['fixtures'].stale:
        raise ValueError('Fresh official FPL fixtures and clubs are required for the weekly board')
    next_state = {'season':season, 'recent_competition_listings':schedule_data.remember_listings(supplement, now),
                  'calendar':{r['key']:r for r in schedule}}
    return payload, client, config['presentation'], next_state
