"""Reuse the user's pinned WC/FH fixture equations and verified match archive."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from types import SimpleNamespace

import pandas as pd

from .config import load as load_config
from .temporal import safe_match_frame, replay_bootstrap, instant, Snapshots

from .forecast_compat import install_forecast_source, install_team_aliases


BUNDLED_MODEL = Path(__file__).resolve().parents[1] / "day3_fixture_forecast.py"


def module(client, config: dict) -> ModuleType:
    """Load the bundled, checksum-pinned baseline without fetching remote code."""
    data = BUNDLED_MODEL.read_bytes()
    if hashlib.sha256(data).hexdigest() != config["vortex_sha256"]:
        raise ValueError("Bundled VORTEX model checksum mismatch")
    spec = importlib.util.spec_from_file_location("fpl_fdr_vortex_baseline", BUNDLED_MODEL)
    model = importlib.util.module_from_spec(spec)
    # Execute only the bytes just verified, never an unverified cached .pyc.
    exec(compile(data, str(BUNDLED_MODEL), "exec"), model.__dict__)
    install_team_aliases(model)
    install_forecast_source(model)
    # The original parallel CSV reader also goes through the shared courtesy limiter.
    def upstream_get(url, **options):
        data = client.request(url, binary=True)
        return SimpleNamespace(content=data, raise_for_status=lambda: None)
    model.requests = SimpleNamespace(get=upstream_get, RequestException=RuntimeError)
    return model


def collect(model: ModuleType, client, boot: dict, fixtures: list[dict], root: Path, now: datetime, offline_core: Path | None = None):
    """Return baseline projections plus raw evidence; all current completed matches must reconcile."""
    core = offline_core or model.refresh_fpl_core(boot, fixtures, root, now, client)
    if offline_core is None:
        # This is observed collection completion, not invented historical xG availability.
        observed = datetime.now(timezone.utc).isoformat()
        manifest = json.loads((root/'fpl_core_refresh_report.json').read_text())
        receipt = Snapshots(root/'source-history').record('core_inputs',manifest,
                     'https://github.com/olbauday/FPL-Core-Insights',observed,observed,
                     availability_evidence='verified_collection_complete')
        (root/'core_observation.json').write_text(json.dumps(receipt,indent=2))
    baseline = model.rebuild(boot, fixtures, core, root, now)
    raw, source_name = model._vx_try_build_fpl_core_team_match_raw()
    if raw is None or raw.empty:
        raise ValueError("VORTEX raw match evidence unavailable")
    raw.to_csv(root / "matched_team_history.csv", index=False)
    (root / "vortex_forecasts.json").write_text(json.dumps(baseline, indent=2))
    return baseline, raw


def replay(model: ModuleType, raw: pd.DataFrame, boot: dict, fixtures: list[dict], cutoff: datetime, root: Path, *, observed_inputs=None, strict=False, completion_hours=None) -> list[dict]:
    """Reconstruct baseline using only matches before cutoff; historical news is excluded."""
    cutoff = instant(cutoff)
    if strict:
        if observed_inputs is None:
            raise ValueError('Strict replay needs original bootstrap/fixture observations')
        boot = observed_inputs.latest('bootstrap',cutoff)
        fixtures = observed_inputs.latest('fixtures',cutoff)
        if boot is None or fixtures is None:
            raise ValueError('No original pre-cutoff source snapshots; strict replay unavailable')
    if completion_hours is None:
        completion_hours = load_config()['strength']['completion_buffer_hours']
    known = safe_match_frame(raw,cutoff,strict=strict,completion_hours=completion_hours)
    dated = []
    for fixture in fixtures:
        row = dict(fixture)
        row["finished"] = bool(row.get("finished") and row.get("kickoff_time") and pd.Timestamp(row["kickoff_time"])+timedelta(hours=completion_hours) < pd.Timestamp(cutoff))
        if not row['finished']:
            for field in ('team_h_score','team_a_score'):
                row[field] = None
            if 'stats' in row:
                row['stats'] = []
            if 'minutes' in row:
                row['minutes'] = 0
            for field in ('started','finished_provisional'):
                if field in row:
                    row[field] = False
        dated.append(row)
    replay_boot = replay_bootstrap(boot)
    original = model._vx_try_build_fpl_core_team_match_raw
    model._vx_try_build_fpl_core_team_match_raw = lambda: (known.copy(), "time-filtered reconstructed archive")
    try:
        # Historical replay never reads mutable current context/news override files.
        root.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(prefix='deadline-replay-',dir=root) as isolated:
            return model.rebuild(replay_boot,dated,model.PHASE1_FPL_CORE_ROOT,Path(isolated),cutoff)
    finally:
        model._vx_try_build_fpl_core_team_match_raw = original
