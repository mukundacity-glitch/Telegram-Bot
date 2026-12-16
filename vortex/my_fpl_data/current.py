"""Download the current verified MY-FPL-DATA edition without choosing a model version."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
import zipfile

from .verify_forecast import validate, stamp

API = "https://api.github.com/repos/mukundacity-glitch/MY-FPL-DATA"
WORKFLOW = "live-math-forecast.yml"
ARTIFACT = "vortex-forecast-edition"
BOOTSTRAP = "https://fantasy.premierleague.com/api/bootstrap-static/"
MAX_ZIP = 128 * 1024 * 1024
MAX_FILE = 256 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024
METRIC = re.compile(r"metrics/[a-z0-9_]+\.(json|csv|parquet)\Z")

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None

def read_limited(response, maximum):
    raw = response.read(maximum+1)
    if len(raw)>maximum:
        raise ValueError("Download exceeds size limit")
    return raw

def github_request(path, token):
    return Request(API+path, headers={"Accept":"application/vnd.github+json",
        "Authorization":"Bearer "+token,"X-GitHub-Api-Version":"2022-11-28",
        "User-Agent":"fpl-vortex-current/1"})

def github_json(path, token):
    try:
        with build_opener(NoRedirect()).open(github_request(path,token),timeout=30) as r:
            return json.loads(read_limited(r,8*1024*1024))
    except HTTPError as exc:
        raise ValueError("GitHub metadata request failed: HTTP "+str(exc.code)) from None

def artifact_zip(artifact_id, token):
    if type(artifact_id) is not int or artifact_id<=0:
        raise ValueError("Invalid artifact identity")
    try:
        with build_opener(NoRedirect()).open(github_request(
                f"/actions/artifacts/{artifact_id}/zip",token),timeout=30) as r:
            return read_limited(r,MAX_ZIP)
    except HTTPError as exc:
        if exc.code not in (302,303,307,308):
            raise ValueError("Artifact download failed: HTTP "+str(exc.code)) from None
        location=exc.headers.get("Location")
        exc.close()
    url=urlsplit(location or "")
    if url.scheme!="https" or not url.hostname or url.username or url.password:
        raise ValueError("Unsafe artifact redirect")
    # Never forward the repository token to the signed storage URL.
    with urlopen(Request(location,headers={"User-Agent":"fpl-vortex-current/1"}),timeout=60) as r:
        return read_limited(r,MAX_ZIP)

def official_target(now):
    req=Request(BOOTSTRAP,headers={"User-Agent":"fpl-vortex-current/1"})
    with urlopen(req,timeout=30) as r:
        data=json.loads(read_limited(r,8*1024*1024))
    events=data["events"]
    upcoming=[e for e in events if stamp(e["deadline_time"])>now]
    if not upcoming:
        raise ValueError("No upcoming official FPL gameweek")
    event=min(upcoming,key=lambda e:stamp(e["deadline_time"]))
    year=stamp(next(e["deadline_time"] for e in events if e["id"]==1)).year
    return f"{year}-{(year+1)%100:02d}",event["id"],stamp(event["deadline_time"])

def safe_extract(raw, directory):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos=archive.infolist()
        names=[i.filename for i in infos]
        if len(set(names))!=len(names) or sum(i.file_size for i in infos)>MAX_TOTAL:
            raise ValueError("Duplicate or oversized artifact members")
        for i in infos:
            name=i.filename
            if i.is_dir():
                if name!="metrics/":
                    raise ValueError("Unexpected artifact directory")
                continue
            if name not in ("current-predictions.json","receipt.json") and not METRIC.fullmatch(name):
                raise ValueError("Unexpected artifact path")
            if i.file_size>MAX_FILE or (i.external_attr>>16)&0o170000==0o120000:
                raise ValueError("Oversized or symbolic-link artifact member")
            dest=directory/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            with archive.open(i) as src,dest.open("xb") as out:
                shutil.copyfileobj(src,out,1024*1024)

def verify_metrics(root, receipt):
    directory=root/"metrics"
    manifest=json.loads((directory/"manifest.json").read_bytes())
    for k in ("season","start_gameweek","through_gameweek","calculated_at",
              "target_deadline","forecast_sha256","engine_commit","run_id","run_attempt"):
        if manifest["metadata"][k]!=receipt[k]:
            raise ValueError("Metric edition identity mismatch: "+k)
    hashes=manifest["sha256"]
    required={"xpts","xmins","xg","xa","xgi","fdr","defcon","clean_sheets",
              "starting_probability","team_goals","match_probabilities","player_horizon"}
    if not {name+"."+ext for name in required for ext in ("json","csv","parquet")} <= set(hashes):
        raise ValueError("Missing required metric export")
    if not {"wildcard.json","free_hit.json","lineups.json","lineup_picks.json"} <= set(hashes):
        raise ValueError("Missing decision export")
    if set(hashes)!={p.name for p in directory.iterdir() if p.name!="manifest.json"}:
        raise ValueError("Metric manifest does not cover every file")
    for name,digest in hashes.items():
        if not METRIC.fullmatch("metrics/"+name) or name=="manifest.json":
            raise ValueError("Unsafe metric manifest path")
        with (directory/name).open("rb") as stream:
            actual=hashlib.file_digest(stream,"sha256").hexdigest()
        if actual!=digest:
            raise ValueError("Metric checksum mismatch: "+name)
    return manifest

def fetch_current(output, *, token, now=None, get_json=github_json,
                  download=artifact_zip, target=official_target):
    output=Path(output)
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new output directory")
    now=now or datetime.now(timezone.utc)
    season,gw,deadline=target(now)
    runs=get_json("/actions/workflows/"+WORKFLOW+"/runs?branch=main&status=success&per_page=1",token)["workflow_runs"]
    if not runs:
        raise ValueError("No successful current forecast run")
    run=runs[0]
    if (run["head_branch"],run["conclusion"],run["status"],run["path"])!=(
            "main","success","completed",".github/workflows/"+WORKFLOW):
        raise ValueError("Unexpected workflow provenance")
    artifacts=get_json(f"/actions/runs/{run['id']}/artifacts?per_page=100",token)["artifacts"]
    matches=[a for a in artifacts if a["name"]==ARTIFACT and not a["expired"]]
    if len(matches)!=1:
        raise ValueError("Missing or ambiguous forecast artifact")
    raw=download(matches[0]["id"],token)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fpl-current-",dir=output.parent) as tmp:
        stage=Path(tmp)/"edition"
        stage.mkdir()
        safe_extract(raw,stage)
        receipt=validate(stage,now=now,season=season,gameweek=gw,deadline=deadline)
        if (receipt["engine_commit"],str(receipt["run_id"]),str(receipt["run_attempt"]))!=(
                run["head_sha"],str(run["id"]),str(run["run_attempt"])):
            raise ValueError("Forecast receipt does not match selected run")
        verify_metrics(stage,receipt)
        if output.exists() or output.is_symlink():
            raise ValueError("Output appeared during download")
        stage.rename(output)
    return receipt

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    token=os.environ.get("FPL_DATA_READ_TOKEN")
    if not token:
        p.error("Set FPL_DATA_READ_TOKEN with MY-FPL-DATA Actions: Read access")
    try:
        receipt=fetch_current(args.output,token=token)
    except (ValueError,KeyError,OSError,zipfile.BadZipFile) as exc:
        p.error(str(exc))
    print("Current verified edition:",receipt["season"],"GW",receipt["start_gameweek"],
          receipt["forecast_sha256"])
