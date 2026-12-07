"""Reconstruct the unchanged VORTEX baseline before developing a challenger."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from .config import load
from .feeds import Client
from .source import collect, module, replay


def run(boot: dict, fixtures: list[dict], model, raw, root: Path, *, completion_hours=None) -> list[dict]:
    """Evaluate every completed GW at its own deadline, using no present-day injuries."""
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    events = {int(e["id"]): e for e in boot["events"]}
    for gw in sorted({int(f["event"]) for f in fixtures if f.get("finished") and f.get("event")}):
        cutoff = datetime.fromisoformat(events[gw]["deadline_time"].replace("Z", "+00:00"))
        predictions = {int(r["fixture_id"]): r for r in replay(model, raw, boot, fixtures, cutoff, root, completion_hours=completion_hours)}
        for f in fixtures:
            if f.get("event") != gw or not f.get("finished"):
                continue
            prediction = predictions.get(int(f["id"]))
            if prediction is None:
                raise ValueError(f"Baseline missing completed fixture {f['id']}")
            rows.append({"fixture_id": f["id"], "gameweek": gw, "cutoff": cutoff.isoformat(),
                         "kickoff": f["kickoff_time"], "home_team_id": f["team_h"], "away_team_id": f["team_a"],
                         "home_goals": f["team_h_score"], "away_goals": f["team_a_score"],
                         "baseline_home_xg": prediction["model_lambda_home"], "baseline_away_xg": prediction["model_lambda_away"],
                         "baseline_home_cs": prediction["home_clean_sheet_probability"], "baseline_away_cs": prediction["away_clean_sheet_probability"]})
    (root / "baseline_predictions.json").write_text(json.dumps(rows, indent=2))
    return rows


def main():
    """Run a saved-payload baseline audit; output remains distinct from live forecasts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = load()
    args.output.mkdir(parents=True, exist_ok=True)
    boot = json.loads((args.snapshot / "bootstrap-static.json").read_text())
    fixtures = json.loads((args.snapshot / "fixtures.json").read_text())
    receipt = json.loads((args.snapshot / "rebuild_inputs/fpl_core_refresh_report.json").read_text())
    client = Client(args.output, config["source"])
    model = module(client, args.output, config["source"])
    _, raw = collect(model, client, boot, fixtures, args.output, datetime.fromisoformat(receipt["checked_at"]), args.snapshot / "rebuild_inputs/fpl_core_live" / receipt["commit"])
    rows = run(boot, fixtures, model, raw, args.output)
    print(json.dumps({"completed_fixtures": len(rows), "gameweeks": len({r['gameweek'] for r in rows}), "kind": "reconstructed baseline, not archived historical forecasts"}))


if __name__ == "__main__":
    main()
