"""Attach verified priority content to #17/#21 without another channel post."""
from datetime import timedelta
import re

from .fpl import upcoming_deadline


def press_notes(snapshot, now, *, find=None):
    from .matchday_press import matchdays
    from .press_sources import SITES, official, lookup
    day = next((d for d in matchdays(snapshot,now) if d["gw"]==snapshot.gameweek()),None)
    if not day:
        return []
    find=find or lookup
    facts=[]
    # Collect the most relevant verified information rather than waiting for
    # a full press round. FPL injury flags already cover the remaining clubs.
    severity = {}
    for p in snapshot.players:
        if p.get("news") and p.get("status") not in ("a",None):
            try:
                pop=float(p.get("selected_by_percent") or 0)
            except (TypeError,ValueError):
                continue
            severity[p["team"]]=max(pop,severity.get(p["team"],0))
    candidates=sorted(day["pairs"],key=lambda key:(-severity.get(int(key),0),int(key)))
    for key in candidates[:3]:
        club=snapshot.teams[int(key)]
        opp=snapshot.teams[day["pairs"][key]]
        try:
            row=find(club,opp,now,day["first"]-timedelta(days=5))
            if row and row.get("news") and official(row["url"],SITES[club["name"]]):
                facts.append({"club":club["short_name"],"news":row["news"],"url":row["url"]})
        except (RuntimeError,OSError,KeyError,TypeError,ValueError):
            continue
        if len(facts)>=2:
            break
    return facts


def value_notes(snapshot,now):
    from .autonomous_content import Evidence
    from .autonomous_schedule import Slot
    from .value_xi import build
    evidence=Evidence(snapshot,now)
    summary=build(Slot("task1","value-board",0),snapshot,now,evidence)
    fact=summary.extra
    names={p["id"]:snapshot.name(p) for p in summary.players}
    return {
        "xi":[names[k] for k in fact["xi"]],"formation":fact["formation"],
        "captain":names[fact["captain"]],"vice":names[fact["vice"]],
        "total":fact["total"],"method":fact["method"],"cost":fact["cost"],
    }


def enrich(key, board, snapshot, now, *, press=press_notes, value=value_notes):
    if key not in {"thu-injuries","wed-team-desk"}:
        return board
    if not (deadline:=upcoming_deadline(snapshot)) or now>=deadline:
        return board
    if key=="thu-injuries":
        notes=press(snapshot,now)
        if not notes:
            return board
        # Link to the verified evidence without claiming a complete roundup.
        lines=["Club press updates (verified, partial):"]
        for row in notes:
            text=" ".join(re.sub(r"#\w+","",row["news"]).split())
            lines.append(f'{row["club"]}: {text[:145].rstrip()} {row["url"]}')
        addition="\n".join(lines)
    else:
        from .editorial_inputs import RequiredInput
        try:
            notes=value(snapshot,now)
        except (RequiredInput,RuntimeError,OSError,TypeError,ValueError,KeyError):
            # Keep the independent Decision Desk; do not label it as an XI.
            return board
        addition=(f'Value Board: {notes["formation"]}, £{notes["cost"]/10:.1f}m, '
                  f'{notes["total"]:.1f} {notes["method"]} incl. captain. '
                  f'C: {notes["captain"]}; VC: {notes["vice"]}.\n'
                  +", ".join(notes["xi"]))
    base=board["caption"].strip()
    if len(base)+len(addition)+2>998 and key=="thu-injuries":
        addition="\n".join(addition.splitlines()[:2])
    if len(base)+len(addition)+2>998:
        return board
    return {**board,"caption":base+"\n\n"+addition,
            "facts":{**board["facts"],"fixture_briefing":notes}}
