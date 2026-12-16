"""One HTML renderer for interactive sheets and exact 8K UHD PNG exports."""
from __future__ import annotations

import csv
import html
import json
import os
from pathlib import Path
from statistics import mean
from decimal import Decimal, ROUND_HALF_DOWN
from datetime import timedelta
from .schedule import LEAD_IN_DAYS, instant



SOCIAL_MARKS = {
    "x": '<path d="M18.9 2H22l-6.8 7.8L23.2 22h-6.3L12 14.6 5.5 22H2.3l7.9-9L.8 2h6.5l4.5 6.8L18.9 2Zm-1.1 18h1.8L6.3 3.9H4.4L17.8 20Z"/>',
    "youtube": '<path d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2 31 31 0 0 0 0 12a31 31 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1A31 31 0 0 0 24 12a31 31 0 0 0-.5-5.8ZM9.6 15.6V8.4l6.3 3.6-6.3 3.6Z"/>',
    "instagram": '<rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="17.5" cy="6.5" r="1.2"/>'
}


def aggregate(rows: list[dict], weeks: list[int], mode: str = "overall") -> dict:
    """Average FDR/CS per fixture, goals per gameweek including real blank zeros."""
    return {"fdr": mean(r[mode + "_fdr"] for r in rows) if rows else None,
            "goals": sum(r["projected_goals"] for r in rows) / len(weeks),
            "cs": mean(r["cs_probability"] for r in rows) if rows else None}


def rating(row: dict, mode: str) -> float | None:
    """Official ratings may be missing; do not silently substitute VORTEX."""
    return row.get('official_fdr') if mode == 'official' else row.get(mode + '_fdr')


def ordered_teams(payload: dict, weeks: list[int], kind: str, mode: str = 'overall') -> list[dict]:
    """Sort on remaining fixtures for the season map; blanks remain undefined."""
    from .views import eligible
    def key(team):
        values = [rating(r,mode) for r in eligible(payload['rows'],kind) if r['team_id']==team['id'] and (kind=='season' or r['gameweek'] in weeks) and rating(r,mode) is not None]
        if kind in ('cs','goals'):
            rows = [r for r in payload['rows'] if r['team_id']==team['id'] and r['gameweek'] in weeks]
            score = mean(r['cs_probability' if kind=='cs' else 'projected_goals'] for r in rows) if rows else 0
            return (not rows, -score, team['name'])
        return (not values, mean(values) if values else 0, team['name'])
    return sorted(payload['teams'], key=key)


def rounded_metric(metric, value):
    """Display precision first; exact halfway values round to the lower number."""
    if value is None:
        return None
    d = Decimal(str(value))
    if metric == 'cs':
        return (d * 100).quantize(Decimal('1'), rounding=ROUND_HALF_DOWN)
    return d.quantize(Decimal('.1' if metric == 'fdr' else '.01'), rounding=ROUND_HALF_DOWN)


def metric_band(metric, value):
    v = rounded_metric(metric, value)
    if v is None:
        return 'unknown'
    if metric == 'fdr':
        return 'green' if v <= Decimal('2.6') else 'cyan' if v <= Decimal('3.5') else 'grey' if v <= Decimal('4.0') else 'red'
    if metric == 'goals':
        # The specified 1.01–1.09 gap stays in the lower numerical grey band.
        return 'green' if v > Decimal('1.50') else 'cyan' if v >= Decimal('1.10') else 'grey' if v >= Decimal('.61') else 'red'
    if metric == 'cs':
        return 'green' if v > 40 else 'cyan' if v >= 29 else 'grey' if v >= 16 else 'red'
    raise ValueError(metric)


def metric_text(metric, value):
    v = rounded_metric(metric, value)
    return '—' if v is None else str(v) + ('%' if metric == 'cs' else '')


def empty_fixture_cell(description: str, *, track: str = '', span: int = 1) -> str:
    """Use one neutral marker for an empty grid cell, with context available in HTML."""
    detail = html.escape(description, quote=True)
    return (f'<td colspan="{span}" class="blank empty-fixture {track}" '
            f'title="{detail}" aria-label="{detail}">—</td>')


def fixture_cell(row: dict, mode: str, config: dict, schedule: bool = False, kind: str = 'rolling') -> str:
    """Opponent, explicit venue and number carry meaning independently of colour."""
    value = rating(row, mode)
    metric = 'cs' if kind == 'cs' else 'goals' if kind == 'goals' else 'fdr'
    shown_value = row['cs_probability'] if metric == 'cs' else row['projected_goals'] if metric == 'goals' else value
    colour = metric_band(metric, shown_value)
    if kind == 'favourable' and colour not in ('green', 'cyan'):
        colour = 'muted-fixture'
    label = f"{row['opponent']} [{row['venue']}]" if kind not in ('season','rolling-fdr') else f"{row['opponent']}[{row['venue']}]"
    tooltip = f"{row['team']} vs {row['opponent']} · venue {row['venue']} · VORTEX A {row['attack_fdr']:g} / D {row['defence_fdr']:g} / overall {row['overall_fdr']:g} · Official {row.get('official_fdr') or 'unknown'} · xG {row['projected_goals']:.2f} for / {row['projected_goals_against']:.2f} against · W/D/L {row['win_probability']:.0%}/{row['draw_probability']:.0%}/{row['loss_probability']:.0%} · CS {row['cs_probability']:.0%} · {row['status']} · {row.get('rest_basis','unknown')}"
    if row.get('finished'):
        tooltip += f" · FT {row.get('actual_goals_for','?')}–{row.get('actual_goals_against','?')}"
    content = f'<b>{html.escape(label)}</b><span class="fdr-value">{metric_text(metric, shown_value)}</span>'
    if kind == 'rolling':
        content += f'<span class="stack-metric {metric_band("cs", row["cs_probability"])}">{metric_text("cs", row["cs_probability"])}</span>'
        content += f'<span class="stack-metric {metric_band("goals", row["projected_goals"])}">{metric_text("goals", row["projected_goals"])}</span>'
    if kind == 'season':
        content += '<span class="season-metrics">' + f'<span class="{metric_band("goals", row["projected_goals"])}">{metric_text("goals", row["projected_goals"])}</span><span class="{metric_band("cs", row["cs_probability"])}">{metric_text("cs", row["cs_probability"])}</span></span>'
    if row.get('finished') and kind not in ('rolling', 'season', 'rolling-fdr'):
        content += f'<small>FT {row.get("actual_goals_for","?")}–{row.get("actual_goals_against","?")}</small>'
    if schedule:
        date = (row.get('kickoff') or '')
        content += f'<small>{date[8:10]}/{date[5:7]} {date[11:16]} UTC</small>' if date else '<small>DATE TBC</small>'
        days = row.get('rest_days')
        text = 'REST ?' if days is None else f'{days:.2f}d · ' + ('ALL CLUB' if row['rest_basis']=='all club competitions' else 'PL / KNOWN')
        content += f'<small class="{"risk" if row.get("short_rest") else "rest"}">{text}' + (' · &lt;3d RISK' if row.get('short_rest') else '') + '</small>'
        for event in row.get('schedule_events',[]):
            tip = f"{event['type']}: {event.get('opponent','window')} · {event['start_utc']} · {event['source']}"
            content += f'<small class="event" data-type="{event["type"]}" title="{html.escape(tip,quote=True)}">{html.escape(event["type"])} {event["start_utc"][8:10]}/{event["start_utc"][5:7]} {html.escape(event.get("opponent", ""))} {html.escape(event.get("venue",""))}</small>'
    return f'<button class="fixture {colour}{" played" if row.get("finished") else ""}" data-tip="{html.escape(tooltip,quote=True)}" aria-label="{html.escape(tooltip,quote=True)}">{content}</button>'


def rolling_table(payload, weeks, assets, config, mode):
    """Eight-GW broadcast board: separate FDR, goals and CS columns per week."""
    from .views import next_gameweek
    current = next_gameweek(payload)
    head = f'<thead><tr><th rowspan="2" class="team">RANK / CLUB / {len(payload["teams"])}</th>'
    for week in weeks:
        head += f'<th colspan="3" class="gw-head {"current" if week==current else ""}">GW{week}</th>'
    head += '<th class="avg summary-start" rowspan="2">AVG<br>FDR</th><th class="avg" rowspan="2">Σ<br>GOALS</th><th class="avg" rowspan="2">AVG<br>CS %</th></tr><tr>'
    head += ''.join('<th class="gw-start">FDR</th><th>PROJ<br>GOALS</th><th>CS<br>ODDS %</th>' for _ in weeks) + '</tr></thead><tbody>'
    body = []
    for team in ordered_teams(payload,weeks,'rolling',mode):
        rows = [r for r in payload['rows'] if r['team_id']==team['id'] and r['gameweek'] in weeks]
        values = [rating(r,mode) for r in rows if rating(r,mode) is not None]
        avg = mean(values) if values else None
        goals = sum(r['projected_goals'] for r in rows) if rows else None
        avg_goals = mean(r['projected_goals'] for r in rows) if rows else None
        cs = mean(r['cs_probability'] for r in rows) if rows else None
        badge = assets['badges'].get(str(team['id']))
        logo = f'<img src="{badge}" alt="">' if badge else ''
        line = f'<tr data-team="{team["id"]}" data-name="{html.escape(team["name"],quote=True)}" data-fdr="{avg if avg is not None else 99}" data-goals="{goals if goals is not None else -1}" data-cs="{cs if cs is not None else -1}"><th class="team" scope="row"><span class="rank" aria-hidden="true"></span>{logo}<span>{html.escape(team["name"])}</span></th>'
        for week in weeks:
            games = sorted((r for r in rows if r['gameweek']==week),key=lambda r:r.get('kickoff') or '')
            if not games:
                line += empty_fixture_cell('No Premier League fixture assigned to this gameweek',
                                           track='gw-start', span=3)
                continue
            n = len(games)
            line += f'<td class="rolling-metric gw-start" data-count="{n}">' + ''.join(fixture_cell(r,mode,config,kind='rolling-fdr') for r in games) + '</td>'
            for metric, key in (('goals','projected_goals'),('cs','cs_probability')):
                line += f'<td class="rolling-metric" data-count="{n}">' + ''.join(f'<span class="number {metric_band(metric,r[key])}">{metric_text(metric,r[key])}</span>' for r in games) + '</td>'
        for metric,value,band_value in (('fdr',avg,avg),('goals',goals,avg_goals),('cs',cs,cs)):
            line += f'<td class="avg {"summary-start" if metric=="fdr" else ""} {metric_band(metric,band_value)}">{metric_text(metric,value)}</td>'
        body.append(line+'</tr>')
    cols = ('<colgroup><col class="club-track">'
            + '<col class="fixture-track"><col><col>' * len(weeks)
            + '<col class="summary-track">' * 3 + '</colgroup>')
    return f'<table class="rolling-grid" style="--rolling-weeks:{len(weeks)}">{cols}{head}'+''.join(body)+'</tbody></table>'


def table(payload: dict, weeks: list[int], assets: dict, config: dict, kind: str = 'rolling', mode: str = 'overall') -> str:
    """Three coordinated views, honest summaries and stable identities after sorting."""
    from .views import eligible, next_gameweek
    if kind in ('calendar','timeline') and weeks:
        return calendar_table(payload, weeks, assets, config, kind, mode)
    if not weeks:
        return '<p class="empty">Season complete. Rolling planning resumes when the next season fixtures are published.</p>'
    if kind == 'rolling':
        return rolling_table(payload,weeks,assets,config,mode)
    span = 1
    current = next_gameweek(payload)
    header = f'<thead><tr><th rowspan="2" class="team">CLUB / {len(payload["teams"])}</th>'
    for week in weeks:
        header += f'<th colspan="{span}" class="{"current" if week==current else ""}">GW{week}' + (' · NOW' if week==current and kind!='season' else '') + '</th>'
    summary_label = 'AVG<br>CS %' if kind=='cs' else 'AVG<br>GOALS' if kind=='goals' else 'AVG<br>FDR'
    summary_headers = f'<th class="avg summary-start" rowspan="2">{summary_label}</th>' + ('<th class="avg" rowspan="2">AVG<br>CS %</th><th class="avg" rowspan="2">AVG<br>GOALS</th>' if kind=='rolling' else '')
    header += summary_headers + '</tr><tr>' + ''.join('<th>OPP / FDR<br>CS % / GOALS</th>' if kind=='rolling' else '<th>Fixture / rest</th>' if kind=='schedule' else '<th>CS ODDS %</th>' if kind=='cs' else '<th>PROJ GOALS</th>' if kind=='goals' else '<th>OPP / FDR<br>G / CS</th>' for _ in weeks) + '</tr></thead><tbody>'
    body=[]
    for team in ordered_teams(payload,weeks,kind,mode):
        rows=[r for r in payload['rows'] if r['team_id']==team['id'] and r['gameweek'] in weeks]
        counted=eligible([r for r in payload['rows'] if r['team_id']==team['id']],kind) if kind=='season' else rows
        values=[rating(r,mode) for r in counted if rating(r,mode) is not None]
        avg=mean(values) if values else None;goals=mean(r['projected_goals'] for r in counted) if counted else None;cs=mean(r['cs_probability'] for r in counted) if counted else None
        image=assets['badges'].get(str(team['id']))
        logo=f'<img src="{image}" alt="">' if image else ''
        line=f'<tr data-team="{team["id"]}" data-name="{html.escape(team["name"],quote=True)}" data-fdr="{avg if avg is not None else 99}" data-goals="{goals if goals is not None else -1}" data-cs="{cs if cs is not None else -1}"><th scope="row" class="team">{logo}<span>{html.escape(team["name"])}</span></th>'
        for week in weeks:
            fixtures=sorted([r for r in rows if r['gameweek']==week],key=lambda r:r['kickoff'] or '')
            edge=payload.get('swings',{}).get(f"{team['id']}:{week}",{}).get('direction','')
            if not fixtures:
                line += empty_fixture_cell('No Premier League fixture assigned to this gameweek')
                continue
            cell=''.join(fixture_cell(r,mode,config,kind=='schedule',kind) for r in fixtures)
            line+=f'<td class="metric group-start {"current" if week==current else ""}" data-swing="{edge}">' + cell + '</td>'

        summary_metric, summary_value = ('cs', cs) if kind=='cs' else ('goals', goals) if kind=='goals' else ('fdr', avg)
        line+=f'<td class="avg summary-start {metric_band(summary_metric, summary_value)}">'+(f'{metric_text(summary_metric, summary_value)}<small>{len(counted)} FX</small>' if summary_value is not None else '—')+'</td>'
        if kind=='rolling':line+=f'<td class="avg {metric_band("cs", cs)}">{metric_text("cs", cs)}</td><td class="avg {metric_band("goals", goals)}">{metric_text("goals", goals)}</td>'
        body.append(line+'</tr>')
    return '<table>'+header+''.join(body)+'</tbody></table>'


# Original, monochrome trophy glyph. The adjacent feed code identifies the competition.
CUP_ICON = ('<svg class="cup-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
            '<path fill="currentColor" d="M6 2h12v2h4v3a6 6 0 0 1-5.2 6L13 16v3h4v3H7v-3h4v-3l-3.8-3'
            'A6 6 0 0 1 2 7V4h4zm0 4H4v1a4 4 0 0 0 2.5 3.7L6 8zm12 0v2l-.5 2.7A4 4 0 0 0 20 7V6z"/>'
            '</svg>')


def competition_label(kind, event):
    """Use explicit competition identity; never infer a competition from a blank."""
    if kind == 'EUROPE':
        competition = ' '.join(str(event.get('competition_code') or event.get('competition') or event.get('competition_name') or '').upper().split())
        return {'UCL':'UCL','UEFA CHAMPIONS LEAGUE':'UCL','CHAMPIONS LEAGUE':'UCL',
                'UEL':'UEL','UEFA EUROPA LEAGUE':'UEL','EUROPA LEAGUE':'UEL',
                'UEC':'UEC','UECL':'UEC','ECL':'UEC','UEFA CONFERENCE LEAGUE':'UEC',
                'UEFA EUROPA CONFERENCE LEAGUE':'UEC','CONFERENCE LEAGUE':'UEC'}.get(competition,'EUR')
    return {'FA_CUP':'FAC','LEAGUE_CUP':'EFL','CHAMPIONSHIP':'CHP',
            'INTERNATIONAL':'INT','CLUB_WORLD_CUP':'CWC','COMMUNITY_SHIELD':'FCS',
            'BREAK':'BRK'}.get(kind,'TBD')


def pending_kickoffs(rows: list[dict], weeks: set[int]) -> dict[int, list[dict]]:
    """A known, unfinished fixture without a kickoff may be pending, not an empty date."""
    by_team = {}
    for row in rows:
        if row['gameweek'] in weeks and 'kickoff' in row and not row['kickoff'] and not row.get('finished'):
            by_team.setdefault(row['team_id'], []).append(row)
    return by_team


def calendar_table(payload, weeks, assets, config, kind, mode, *, calendar_weeks=None):
    """Chronological match-day and recovery boards, from verified dates only."""
    window = set(weeks)
    rows = [r for r in payload['rows'] if r['gameweek'] in window and r.get('kickoff')]
    undated = pending_kickoffs(payload['rows'], window) if kind == 'calendar' else {}
    # Only #1 supplies the unfiltered calendar window. Keep its existing
    # supplemental competition dates while excluding past PL fixture cards.
    bounds_rows = rows if calendar_weeks is None else [
        r for r in payload['rows'] if r['gameweek'] in calendar_weeks and r.get('kickoff')]
    if bounds_rows:
        first = min(instant(r['kickoff']).date() for r in bounds_rows)
        last = max(instant(r['kickoff']).date() for r in bounds_rows)
        if (last-first).days > 90:
            raise ValueError('Date window too wide for daily calendar')
        start = first - timedelta(days=LEAD_IN_DAYS) if kind == 'calendar' else first
        dates = [start+timedelta(days=i) for i in range((last-start).days+1)]
    else:
        dates = []
    known = payload.get('supplemental_schedule',{}).get('events',[])
    by_day = {}
    for r in rows:
        day = instant(r['kickoff']).date()
        by_day.setdefault((r['team_id'],day),[]).append(('PL',r))
    for t in payload['teams']:
        for e in known:
            if t.get('short_name') not in e.get('team_codes',[]):
                continue
            day = instant(e['start_utc']).date()
            if day in dates and (day >= first or e['type'] not in ('BREAK', 'INTERNATIONAL')):
                by_day.setdefault((t['id'],day),[]).append((e['type'],e))
    if kind=='calendar':
        dates = [d for d in dates if any(k[1]==d for k in by_day)]
    is_calendar = kind == 'calendar'
    date_count = max(1, len(dates) + bool(undated))
    # Compact club and average tracks fund the lead-in columns without lowering the date typography.
    base_count = max(1, sum(d >= first for d in dates) + bool(undated)) if dates else 1
    header = '<thead><tr><th class="team"># / CLUB</th>' if is_calendar else '<thead><tr><th class="team">RANK / CLUB / '+str(len(payload['teams']))+'</th>'
    for d in dates:
        gws = sorted({r['gameweek'] for r in rows if instant(r['kickoff']).date() == d})
        if gws:
            label = ' / '.join(f'GW{gw}' for gw in gws)
        elif is_calendar:
            scheduled = {kind for (_, day), items in by_day.items() if day == d for kind, _ in items}
            label = 'CUP' if scheduled - {'BREAK','INTERNATIONAL'} else 'INT' if 'INTERNATIONAL' in scheduled else 'BREAK'
        else:
            label = 'CUP/EUR'
        phase = ' class="lead-in"' if is_calendar and d < first else ''
        header += f'<th scope="col"{phase}>{d:%d.%m}<br>{label}</th>'
    if undated:
        header += '<th scope="col" class="pending-heading">DATE<br>PENDING</th>'
    elif not dates:
        header += '<th scope="col">NO DATED<br>FIXTURES</th>'
    if is_calendar:
        header += '<th scope="col" class="calendar-average" title="Mean FDR of dated Premier League fixtures shown; cup fixtures excluded">AVG<br>FDR</th>'
    averages = {}
    for row in rows:
        value = rating(row, mode)
        if value is not None:
            averages.setdefault(row['team_id'], []).append(value)
    averages = {team_id: mean(values) for team_id, values in averages.items()}
    roster = sorted(payload['teams'], key=lambda t: (averages.get(t['id'], float('inf')), t['name']))
    body=[]
    for rank,t in enumerate(roster if is_calendar else ordered_teams(payload,weeks,'rolling',mode),1):
        badge=assets['badges'].get(str(t['id']))
        logo=f'<img src="{badge}" alt="">' if badge else ''
        name=html.escape(t['name'])
        avg = averages.get(t['id'])
        line=f'<tr data-team="{t["id"]}" data-name="{html.escape(t["name"],quote=True)}" data-fdr="{99 if avg is None else avg}" data-goals="0" data-cs="0"><th class="team" scope="row"><span class="rank">{rank:02d}</span>{logo}<span>{name}</span></th>'
        matchdays=sorted(d for d in dates if any(k not in ('INTERNATIONAL','BREAK') for k,r in by_day.get((t['id'],d),[])))
        for d in dates:
            items=by_day.get((t['id'],d),[])
            if items:
                content=[]
                for k,r in items:
                    if k=='PL':
                        value=rating(r,mode)
                        if kind == 'calendar':
                            rest = r.get('rest_days')
                            rest_basis = r.get('rest_basis') or 'coverage incomplete'
                            note = html.escape(f'{rest:.2f} days between listed club kickoffs · {rest_basis}', quote=True) if rest is not None else 'Previous kickoff interval unavailable'
                            value_text = (f'{int(rest * 24)}h' if r.get('short_rest') else f'{rest:.1f}d') if rest is not None else ''
                            gap = (f'<span class="rest-gap{" short" if r.get("short_rest") else ""}" '
                                   f'title="{note}">{value_text}</span>') if value_text else ''
                            content.append(
                                f'<span class="day-card pl-card {metric_band("fdr",value)}" title="{note}">'
                                f'<b>{html.escape(r["opponent"])}[{html.escape(r["venue"])}]</b>'
                                f'<span class="calendar-fdr-line"><strong>{metric_text("fdr",value)}</strong>{gap}</span>'
                                f'<span class="day-metrics"><span class="{metric_band("goals",r["projected_goals"])}">'
                                f'{metric_text("goals",r["projected_goals"])}</span>'
                                f'<span class="{metric_band("cs",r["cs_probability"])}">'
                                f'{metric_text("cs",r["cs_probability"])}</span></span></span>'
                            )
                        else:
                            content.append(f'<span class="day-card {metric_band("fdr",value)}">{html.escape(r["opponent"])} [{html.escape(r["venue"])}]<br>{metric_text("fdr",value)}</span>')
                    else:
                        label = competition_label(k, r)
                        # Prefer provider-supplied three-letter opponent code. If absent,
                        # use a deterministic visible abbreviation; full identity in tooltip.
                        opponent = str(r.get('opponent') or '').strip()
                        code = str(r.get('opponent_code') or '').strip().upper()
                        if len(code)!=3 or not code.isalnum():
                            code = ''.join(c for c in opponent.upper() if c.isalnum())[:3] or 'TBC'
                        venue = r.get('venue')
                        provenance = ' · previously listed kickoff; result not verified' if r.get('retained_listing') else ''
                        tip = html.escape(f'{k} · {opponent or "TBC"} · {r["start_utc"]} · {r["source"]}{provenance}',quote=True)
                        matchup = html.escape(code + (f' [{venue}]' if venue in ('H','A','N') else ''))
                        if kind == 'calendar':
                            matchup = html.escape(code + (f'[{venue}]' if venue in ('H','A','N') else ''))
                        if k == 'BREAK':
                            content.append(f'<span class="day-card event break-label" data-type="BREAK" title="{tip}">BRK</span>')
                        elif kind == 'calendar':
                            mark = '' if k in ('INTERNATIONAL', 'CHAMPIONSHIP') else CUP_ICON
                            content.append(
                                f'<span class="day-card event" data-type="{html.escape(k,quote=True)}" '
                                f'data-competition="{label}" title="{tip}"><b class="cup-matchup">{matchup}</b>'
                                f'<span class="cup-badge">{mark}<span class="cup-label">{label}</span></span></span>'
                            )
                        else:
                            content.append(f'<span class="day-card event" data-type="{html.escape(k,quote=True)}" data-competition="{label}" title="{tip}">{matchup}<br><span class="cup-label">{label}</span></span>')
                line+=f'<td class="day" data-games="{len(content)}">'+''.join(content)+'</td>'
            elif kind=='timeline':
                before=[m for m in matchdays if m<d];after=[m for m in matchdays if m>d]
                if before and after:
                    gap=(min(after)-max(before)).days
                    band='rest5' if gap>=5 else 'rest4' if gap>=4 else 'rest3' if gap>=3 else 'rest2'
                    line+=f'<td class="day recovery {band}" title="KNOWN MATCH-DATE INTERVAL: {gap} DAYS">{gap}D</td>'
                else:
                    line+='<td class="day blank">—</td>'
            else:
                # An empty date shows no listed fixture, without promising no cup match or rest.
                day_start = instant(d.isoformat() + 'T00:00:00Z')
                day_end = day_start + timedelta(days=1)
                covered = any(c.get('team_code') == t.get('short_name')
                              and instant(c['from_utc']) <= day_start
                              and instant(c['through_utc']) >= day_end
                              for c in payload.get('supplemental_schedule',{}).get('complete_club_coverage',[]))
                detail = ('Verified schedule coverage: no match listed' if covered
                          else 'No fixture listed for this date; other competitions may be incomplete')
                line += empty_fixture_cell(detail, track='day')
        if undated:
            pending = undated.get(t['id'], [])
            if pending:
                detail = 'Kickoff date pending: ' + ', '.join(
                    f"GW{r['gameweek']} vs {r['opponent']}" for r in pending
                )
                detail = html.escape(detail, quote=True)
                line += f'<td class="day pending-date" title="{detail}" aria-label="{detail}">TBD</td>'
            else:
                line += empty_fixture_cell('No known fixture awaiting a date', track='day')
        elif not dates:
            line += empty_fixture_cell('No dated fixture available in this view', track='day')
        if is_calendar:
            if avg is None:
                line += empty_fixture_cell('No dated Premier League fixtures with FDR', track='calendar-average')
            else:
                line += f'<td class="calendar-average {metric_band("fdr",avg)}">{metric_text("fdr",avg)}</td>'
        body.append(line+'</tr>')
    tracks = ('<colgroup><col class="calendar-club-track">' + '<col>' * date_count
              + '<col class="calendar-avg-track"></colgroup>') if is_calendar else ''
    return (f'<table class="date-grid" style="--date-count:{date_count};--base-date-count:{base_count}">'
            + tracks + header + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table>')


def page(payload: dict, weeks: list[int], assets: dict, config: dict, *, kind: str = 'rolling', capture: bool = False, title: str = '', width: int | None = None, height: int | None = None, edition: str = '', calendar_weeks: list[int] | None = None) -> str:
    """Use one design system in full HTML and sharp, fixed-aspect exports."""
    stamp=payload.get('generated_at_utc',payload['as_of_utc'])[:19].replace('T',' ')
    period=f'GW{weeks[0]}–{weeks[-1]}' if weeks else 'SEASON COMPLETE'
    footer=''.join(f'<span><svg viewBox="0 0 24 24" aria-label="{key}">{SOCIAL_MARKS[key]}</svg>{html.escape(value)}</span>' for key,value in config['socials'].items())
    css=Path(__file__).with_name('style.css').read_text()
    css+=f':root{{--body:{config["body_font_px"]}px;--canvas-w:{width or config["width"]}px;--canvas-h:{height or config["height"]}px}}'
    if kind=='season':css+=':root{--fixture-width:84px}'
    controls='' if capture or kind in ('cs','goals','calendar','timeline') else '<nav aria-label="Table controls">'+''.join(f'<button data-mode="{m}" aria-pressed="{str(m=="overall").lower()}">{label}</button>' for m,label in [('overall','VORTEX overall'),('attack','Attack'),('defence','Defence'),('official','Official FPL')])+'<label>Team <input id="team-filter" placeholder="Filter clubs"></label><label>Sort <select id="sort"><option value="fdr">Easiest first</option><option value="goals">Most projected goals</option><option value="cs">Highest CS odds</option><option value="name">Club name</option></select></label></nav>'
    modes=['overall'] if capture else (['overall'] if kind in ('cs','goals','calendar','timeline') else ['overall','attack','defence','official'])
    grid=''.join(f'<section data-panel="{mode}" {"hidden" if mode!="overall" else ""}>'+(
        calendar_table(payload,weeks,assets,config,kind,mode,calendar_weeks=calendar_weeks)
        if kind == 'calendar' and calendar_weeks is not None else table(payload,weeks,assets,config,kind,mode)
    )+'</section>' for mode in modes)
    odds=payload.get('odds_updated_utc');odds='Odds updated '+odds[:19].replace('T',' ')+' UTC' if odds else 'ODDS UNAVAILABLE · MODEL ONLY'
    context=('RANKED BY REMAINING FIXTURES · HISTORICAL FORECASTS RECONSTRUCTED · FT AVAILABLE IN TOOLTIP' if kind=='season' else '20 CLUBS / RANKED BY AVERAGE FDR / GOALS SUMMED · FDR & CS PER FIXTURE' if kind=='rolling' else html.escape(payload.get('schedule_status','PL-only: supplemental fixtures unavailable')) if kind in ('schedule','calendar','timeline') else '8-GW HORIZON · PER-FIXTURE MODEL ESTIMATES · ALL CLUBS')
    keys = [('green','FDR 1.0–2.6 / GOALS &gt;1.50 / CS &gt;40%'), ('cyan','FDR 2.7–3.5 / GOALS 1.10–1.50 / CS 29–40%'), ('grey','FDR 3.6–4.0 / GOALS 0.61–1.00 / CS 16–28%'), ('red','FDR 4.1–5.0 / GOALS 0–0.60 / CS 0–15%'), ('empty-fixture','— NO FIXTURE LISTED'), ('unknown','UNKNOWN METRIC')]
    if kind not in ('rolling','season','calendar'):
        keys = [(colour,label.split(' / GOALS')[0]) for colour,label in keys]
    legend = ''.join(f'<span class="key {colour}">{label}</span>' for colour,label in keys)
    if kind == 'favourable':
        legend += '<span class="key unknown">OTHER FIXTURES / UNKNOWN</span>'
    if kind in ('schedule','calendar','timeline'):
        legend += ''.join(f'<span class="key event" data-type="{event}">{label}</span>' for event,label in [('EUROPE','EUR · EUROPE'),('FA_CUP','FAC · FA CUP'),('LEAGUE_CUP','EFL · LEAGUE CUP'),('CHAMPIONSHIP','CHP · CHAMPIONSHIP'),('INTERNATIONAL','INT · INTERNATIONAL'),('BREAK','BRK · BREAK')])
        if kind == 'calendar':
            legend += ''.join(f'<span class="key event" data-competition="{code}">{code} · {name}</span>' for code,name in [('UCL','CHAMPIONS LEAGUE'),('UEL','EUROPA LEAGUE'),('UEC','CONFERENCE LEAGUE'),('CWC','CLUB WORLD CUP'),('FCS','COMMUNITY SHIELD')])
        else:
            legend += '<span class="key risk">&lt;3D CONGESTION</span>'
    if kind=='timeline':
        legend += '<span class="key rest5">5+ DAYS</span><span class="key rest4">4 DAYS</span><span class="key rest3">3 DAYS</span><span class="key rest2">UNDER 3 DAYS</span>'
    if kind in ('calendar','timeline'):
        context += ' · KNOWN MATCHES ONLY; NON-PL FDR NOT ESTIMATED'
    if kind=='calendar':
        context += ' · — = NO FIXTURE LISTED · TBD = KNOWN FIXTURE, DATE PENDING'
    if kind=='calendar':
        odds = 'PALE YELLOW = NON-PL EVENTS · RED REST CHIP = UNDER 72H'
    background = assets.get('background')
    if background:
        css += ':root{--approved-template:url("' + background + '")}'
    canvas_class = (' full-season' if kind=='season' and len(weeks)>15 else '') + (' wide' if (width or config['width'])>1920 else '')
    if background:
        canvas_class += ' approved-template'
    state='STALE INPUTS · ' if payload.get('stale') else ''
    definitions_text = ('MODEL ESTIMATES · H/A = HOME/AWAY · TOTAL GOALS COLOUR BASED ON PER-FIXTURE AVERAGE · GOALS 1.01–1.09 GREY' if kind=='rolling' else 'G = PROJECTED GOALS · CS = CLEAN SHEET PROBABILITY · H/A = HOME/AWAY · SEASON AVG EXCLUDES PLAYED FIXTURES' if kind=='season' else 'AVG FDR = DATED PL FIXTURES ONLY · h/d = HOURS/DAYS SINCE PREVIOUS LISTED CLUB KICKOFF; COVERAGE MAY BE INCOMPLETE · UTC DATES' if kind=='calendar' else 'H HOME / A AWAY / N NEUTRAL · PL: OPPONENT / FDR / GOALS / CS% · NON-PL: VERIFIED COMPETITION ONLY · UTC DATES')
    title_text = html.escape(title)
    season_name = payload['season']
    start_year, sep, end_year = season_name.partition('-')
    if sep and len(start_year) == 4 and start_year.isascii() and start_year.isdigit() and end_year == str(int(start_year) + 1)[-2:]:
        season_name = f'{start_year}/{int(start_year) + 1}'
    season = html.escape(season_name)
    if background:
        first, _, accent = title.partition(' ')
        heading = html.escape(first) + (f' <em>{html.escape(accent)}</em>' if accent else '')
        if edition:
            heading = f'<span class="edition-number">{html.escape(edition)}</span> ' + heading
            css += '.edition-number{color:#59eaff;font-variant-numeric:tabular-nums}'
        header = f'<header aria-label="FPL VORTEX and Premier League"><div><h1>{heading}</h1><p class="season-sub">{season}</p></div></header>'
    else:
        header = f'<header><img class="vortex-logo" src="{assets.get("vortex", "")}" alt="FPL VORTEX"><div><h1>{title_text}</h1><p class="season-sub">{season}</p></div><img class="epl-logo" src="{assets.get("epl", "")}" alt="Premier League"></header>'
    context = (f'<div class="context"><span>{context}</span><span>{html.escape(odds)} · '
               f'{state}Updated {html.escape(stamp)} UTC</span></div>')
    grid_block = f'<div class="scroll" tabindex="0" aria-label="{title_text} fixture table">{grid}</div>'
    board_content = grid_block + context if capture else context + grid_block
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FPL VORTEX {title_text} {period}</title><style>{css}</style><body class="{'capture' if capture else ''}"><main class="sheet {kind}{canvas_class}">{header}{controls}{board_content}<p id="empty-filter" hidden>No clubs match this filter.</p><div class="legend">{legend}</div><div class="definitions">{definitions_text}</div><footer>{footer}<small>{payload['model_version']} · {config['export_version']}</small></footer></main><dialog id="tooltip"><p></p><button id="close-tip">Close</button></dialog><script>{Path(__file__).with_name('table.js').read_text()}</script></body></html>'''


def caption(payload: dict, weeks: list[int], title: str, config: dict) -> str:
    """Include hashtags within the configured X character budget."""
    period=f'GW{weeks[0]}–{weeks[-1]}' if weeks else 'season complete'
    text=f"FPL VORTEX {payload['season']} {period}: {title.lower()}. Compare fixtures and plan transfers, Wildcard or Free Hit. Model estimates; check schedule coverage. {config['hashtags']}"
    if len(text)>config['caption_limit']:raise ValueError('Caption exceeds X limit')
    return text

