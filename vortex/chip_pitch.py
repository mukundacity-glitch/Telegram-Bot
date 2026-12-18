"""Independent WC/Free Hit production pitch stills. Never sends or uploads."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, NamedTemporaryFile
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

CHIPS = {"wildcard": ("Wildcard", "wc_squad_plan"), "free_hit": ("Free Hit", "fh_squad_plan")}
SOURCE = Path(__file__).resolve().with_name("chip_source")

def check_event(boot, expected=None, now=None):
    now = now or datetime.now(timezone.utc)
    events = sorted((datetime.fromisoformat(e["deadline_time"].replace("Z", "+00:00")), int(e["id"]))
                    for e in boot["events"] if not e.get("finished") and e.get("deadline_time"))
    upcoming = [(deadline, gw) for deadline, gw in events if deadline > now]
    if not upcoming or (expected is not None and upcoming[0][1] != int(expected)):
        raise ValueError("Official next gameweek differs from the planned edition; no pitch will be published")
    return upcoming[0][1]

def render_pitch(chip, output_dir, *, expected_gameweek=None):
    """Return an original 3840x2160 PNG and checked facts; subprocess isolates notebook globals."""
    if chip not in CHIPS:
        raise ValueError("Unsupported chip")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="vortex-pitch-") as temp:
        target = Path(temp)
        # Run with a minimal environment. Production social credentials never enter model or render code.
        safe = {k:v for k,v in os.environ.items() if k in ("PATH","HOME","LANG","LC_ALL","PYTHONPATH","PLAYWRIGHT_BROWSERS_PATH","SSL_CERT_FILE","REQUESTS_CA_BUNDLE","CURL_CA_BUNDLE","NODE_EXTRA_CA_CERTS","HTTPS_PROXY","HTTP_PROXY","NO_PROXY","https_proxy","http_proxy","no_proxy","npm_config_cache","VORTEX_CHROMIUM_EXECUTABLE","VX_REMOTION_BROWSER_EXECUTABLE")}
        safe.update(PYTHONUNBUFFERED="1", MPLBACKEND="Agg", WC_FH_OUTPUT_ROOT=str(target/"job"), RUNNER_TEMP=str(target), FPL_MEDIA_ASSET_DIR=str(target/"source"))
        cmd = [os.environ.get("FPL_CHIP_PYTHON") or sys.executable, str(Path(__file__).resolve()), chip, str(target)]
        if expected_gameweek is not None: cmd.extend(["--gw", str(int(expected_gameweek))])
        subprocess.run(cmd, env=safe, cwd=target, check=True, timeout=7200)
        meta = json.loads((target/"pitch.json").read_text())
        path = output_dir/f'{chip}-gw{meta["gameweek"]}.png'
        with NamedTemporaryFile(dir=output_dir, prefix=path.stem+"-", suffix=".partial.png", delete=False) as handle:
            stage = Path(handle.name)
        try:
            shutil.copyfile(target/"pitch.png", stage)
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)
        # The original optimizer owns selection. Retain independent GW inputs
        # for the selected players alongside the preparation receipt.
        from hub_inputs import planning
        import requests
        try:
            def official(route):
                response = requests.get("https://fantasy.premierleague.com/api/"+route, timeout=10)
                response.raise_for_status()
                return response.json()
            view = planning(official("bootstrap-static/"), official("fixtures/"))
            if view["receipt"]["start_gameweek"] != meta["gameweek"]:
                raise ValueError("Pitch and hub gameweek differ")
            selected = {str(p["player_id"]): [p["analytical_xpts"],p["expected_minutes"]]
                        for p in view["players"] if p["player_id"] in meta["player_ids"]
                        and p["coverage"] == "complete"}
            if len(selected) != 15:
                raise ValueError("Incomplete hub squad coverage")
            meta["hub"] = dict(digest=view["receipt"]["forecast_sha256"],
                               through=max(view["settled"]), xpts_minutes=selected)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print("::warning::Pitch comparison unavailable:", type(exc).__name__)
        return path, meta

def work(chip, target, expected=None):
    from PIL import Image
    import requests
    root = Path(target).resolve()
    bundle = root / "source"
    bundle.mkdir()
    original = json.loads((SOURCE / "origin.json").read_text())
    archive = SOURCE / "production-source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != original["bundle_sha256"]:
        raise ValueError("Source archive failed verification")
    with zipfile.ZipFile(archive) as z:
        if any(Path(n).name!=n for n in z.namelist()): raise ValueError("Invalid bundle")
        z.extractall(bundle)
    shutil.copyfile(bundle/"logo1.png", bundle/"logo.png")
    sys.path.insert(0,str(bundle))
    def official():
        r=requests.get("https://fantasy.premierleague.com/api/bootstrap-static/",timeout=30)
        r.raise_for_status()
        return r.json()
    requested=check_event(official(), expected)
    ns={"__name__":"__main__", "CHIP_LABEL":CHIPS[chip][0],"BUNDLED":bundle}
    for cell in sorted(bundle.glob("[0-9][0-9].py")):
        print("Original chip source:",cell.name,flush=True)
        exec(compile(cell.read_text(),str(cell),"exec"),ns)
        if cell.name=="11.py": check_event(ns["_bootstrap"],requested)
    key,contract=next((key,c) for key,c in ns["VX_DATA_CONTRACTS"].items() if c.get("chip")==("freehit" if chip=="free_hit" else "wildcard"))
    if int(contract["gameweek"])!=requested:raise ValueError("Source model chose the wrong gameweek")
    ns["vx_assert_current_snapshot"](contract)
    scene=next(s for s in ns["VX_SCENE_MANIFESTS"][key] if s["visual_type"]==CHIPS[chip][1])
    # Full, settled original scene; no synthetic speech is generated or played. Time selects the
    # source animation position, not players/statistics or typography/graphics.
    timeline=scene["narration_timeline"]
    for i,cue in enumerate(timeline):
        cue.update(start=i*4., speech_end=i*4.+2., end=(i+1)*4.)
        if chip=="free_hit":cue["flight_seconds"]=0.85 if cue["type"]=="players" else 0
    if chip=="wildcard":
        selected=next(c for c in timeline if c["type"]=="week" and int(c["gameweek"])==requested)
    else:
        selected=next(c for c in timeline if c["type"]=="summary")
    seconds=selected["end"]-0.12
    visual=ns["vx_visual_from_manifest"](scene,contract,3840,2160)
    try:
        # Retain the original production scene, hero preparation and composition; only
        # transport the paused frame via Remotion Player instead of hosting a video server.
        import importlib.util
        spec = importlib.util.spec_from_file_location("vortex_original_pitch_still", SOURCE / "still.py")
        still = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(still)
        duration = timeline[-1]["end"]
        props = visual.prepare(None,duration,dict(width=3840,height=2160,fps=24))
        captured = root / "original-pitch.png"
        still.capture(visual.project,chip,seconds,props,captured)
        with Image.open(captured) as frame:
            frame.load()
            image=frame.convert("RGB")
        if image.size!=(3840,2160) or image.convert("L").getextrema()[1]-image.convert("L").getextrema()[0]<60:
            raise ValueError("Original pitch image validation failed")
        plan=contract["slide3_plan"]
        if chip=="wildcard":
            w=scene["masterplan_case"]["weeks"][0]
            xi=w["xi_ids"];bench=w["bench_ids"];cap=w["captain_id"];vice=w["vice_id"];formation=w["formation"]
        else:
            xi=[p["id"] for p in plan["starting_xi"]];bench=[p["id"] for p in plan["bench"]]
            cap=plan["captain"]["id"];vice=plan["vice_captain"]["id"];formation=plan["formation"]
        xi=list(map(int,xi));bench=list(map(int,bench));cap=int(cap);vice=int(vice)
        ids=xi+bench
        if len(xi)!=11 or len(bench)!=4 or len(set(ids))!=15 or cap==vice or not {cap,vice}<=set(xi):
            raise ValueError("Invalid current source XI/bench/captaincy")
        fresh=official();check_event(fresh,requested)
        latest={int(p["id"]):p for p in fresh["elements"]};snap={int(p["id"]):p for p in ns["_bootstrap"]["elements"]}
        for pid in ids:
            if any(snap[pid].get(k)!=latest[pid].get(k) for k in ("code","team","element_type","now_cost","status","chance_of_playing_next_round")):
                raise ValueError("Player or club changed during selection; regenerate, do not publish")
            record=ns["VX_PLAYER_MEDIA"].get(pid) or ns["VX_PLAYER_MEDIA"].get(str(pid)) or {}
            if record.get("photo_kind")!="player" or not Path(record.get("photo") or "/nonexistent").is_file():
                raise ValueError("Official squad portrait missing")
        if Counter(int(latest[p]["element_type"]) for p in ids)!=Counter({1:2,2:5,3:5,4:3}) or max(Counter(latest[p]["team"] for p in ids).values())>3:
            raise ValueError("Current squad is not legal")
        meta=dict(gameweek=requested,chip=chip,formation=formation,captain=latest[cap]["web_name"],vice_captain=latest[vice]["web_name"],captain_id=cap,vice_captain_id=vice,player_ids=ids,starting_xi=xi,bench=bench,width=3840,height=2160,verified_at=datetime.now(timezone.utc).isoformat(),source_snapshot_at=contract.get("source_snapshot_at"),notebook_sha256=original["source_notebook_sha256"],bundle_sha256=original["bundle_sha256"])
        meta["deadline"] = next(e["deadline_time"] for e in fresh["events"] if int(e["id"])==requested)
        meta["player_facts"] = {str(pid): {field:latest[pid].get(field) for field in ("code","team","element_type","now_cost","status","chance_of_playing_next_round")} for pid in ids}
        image.convert("RGB").save(root/"pitch.png",format="PNG")
        meta["png_sha256"] = hashlib.sha256((root/"pitch.png").read_bytes()).hexdigest()
        (root/"pitch.json").write_text(json.dumps(meta))
    finally:ns["VX_BROADCAST_RENDERER"].close()

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("chip",choices=CHIPS);ap.add_argument("target",type=Path);ap.add_argument("--gw",type=int)
    args=ap.parse_args();work(args.chip,args.target,args.gw)
