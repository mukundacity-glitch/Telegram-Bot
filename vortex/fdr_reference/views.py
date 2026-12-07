"""One definition of rolling and season windows shared by HTML and Excel."""
from __future__ import annotations


def next_gameweek(payload: dict) -> int | None:
    """Include a live/unfinished GW; completed is determined from official events."""
    events = payload.get('events', [])
    if events:
        pending = [e['id'] for e in events if not e.get('finished')]
        return min(pending) if pending else None
    pending = [r['gameweek'] for r in payload['rows'] if not r.get('finished',False)]
    return min(pending) if pending else None


def definitions(payload: dict, config: dict) -> list[dict]:
    """Three views only; fixed filenames remain stable as the rolling range advances."""
    first = next_gameweek(payload)
    rolling = [w for w in payload['gameweeks'] if first is not None and first <= w < first + config['rolling_gameweeks']]
    return [{'slug':'01-full-season','title':'SEASON FIXTURE MAP','kind':'season','weeks':payload['gameweeks']},
            {'slug':'02-rolling-8','title':'TRANSFER PLANNING','kind':'rolling','weeks':rolling},
            {'slug':'03-rolling-schedule','title':'SCHEDULE & RECOVERY','kind':'schedule','weeks':rolling}]


def eligible(rows: list[dict], kind: str) -> list[dict]:
    """Full-season ranking uses remaining fixtures, never changes past results."""
    return [r for r in rows if not r.get('finished',False)] if kind=='season' else rows
