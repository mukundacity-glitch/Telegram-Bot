"""The ordered FPL Vortex WC-FH TikTok episodes."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import textwrap
from urllib.parse import urlparse
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from .tiktok_shorts import FPL, FONT, download, github_get, parse_time, timecode

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
FIXTURES = "https://fantasy.premierleague.com/api/fixtures/"
CUTOFF = timedelta(hours=8)

@dataclass(frozen=True)
class Episode:
    key: str
    title: str
    chip: str
    start: int
    end: int
    speed: float
    start_anchor: int
    end_anchor: int
    rebrand: bool = False

EPISODES = (
    Episode("value", "Value Board: Best Team Selection for Gameweek {gw}", "free_hit", 355, 608, 2, 2, 3, True),
    Episode("captain", "Vortex Captain for Gameweek {gw}", "free_hit", 609, 717, 1.5, 3, 4),
    Episode("briefing", "Matchday Briefing for Gameweek {gw}", "free_hit", 9, 203, 2, 0, 1),
    Episode("wildcard", "Wildcard Decision for Gameweek {gw}", "wildcard", 9, 59, 1, 0, 1),
    Episode("fixtures", "Fixture Watch for Gameweek {gw}", "wildcard", 60, 216, 1.5, 1, 2, True),
    Episode("squad", "Squad Build for Gameweek {gw}", "wildcard", 225, 378, 2, 2, 3, True),
    Episode("plan", "Captaincy Plan from Gameweek {gw}", "wildcard", 374, 554, 1.5, 3, 4),
)
GW14_ANCHORS = {
    "free_hit": (8.042, 33.675, 353.516, 608.995, 717.621),
    "wildcard": (8.042, 59.842, 217.300333, 427.723333, 554.763),
}

def read_source(report, chip):
    with ZipFile(report) as archive:
        audit = json.loads(archive.read(f"analysis/{chip}_auto_media_audit.json"))
        scenes = json.loads(archive.read(f"analysis/{chip}_auto_scene_manifest.json"))
    if len(scenes) != 4:
        raise ValueError(f"Unexpected {chip} chapter layout")
    anchors = tuple(audit["opening_duration"] + s["start_seconds"] for s in scenes)
    return int(scenes[0]["gameweek"]), scenes, (*anchors, audit["total_duration"])

def window(episode, anchors, launch):
    if launch:
        return float(episode.start), float(episode.end)
    baseline = GW14_ANCHORS[episode.chip]
    a, b = episode.start_anchor, episode.end_anchor
    start = anchors[a] + episode.start - baseline[a]
    end = anchors[b] + episode.end - baseline[b]
    start = max(0.0, start)
    end = min(end, anchors[-1])
    if end - start < 12:
        raise ValueError(f"{episode.key} has insufficient footage")
    return start, end

def write_subtitles(target, scenes, anchors, episode, start, end, mute_until):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00091622,&H00091622,-1,0,0,0,100,100,0,0,1,2,0,5,110,110,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    cues = [header]
    for scene, offset in zip(scenes, anchors):
        for segment in scene["narration_timeline"]:
            text = segment["narration_text"]
            lo = max(offset + segment["start"], start)
            hi = min(offset + segment["end"], end)
            if hi <= lo:
                continue
            if episode.key == "value":
                text = re.sub(r"This is my Free Hit for Gameweek \d+: ?", "", text, flags=re.I)
                text = re.sub(r"\bfree[ -]hit\b", "squad", text, flags=re.I)
                lo = max(lo, mute_until)
            if hi <= lo or not text.strip():
                continue
            lines = textwrap.wrap(text, width=36, break_long_words=False, break_on_hyphens=False)
            groups = [lines[i:i+2] for i in range(0, len(lines), 2)]
            words = len(text.split())
            elapsed = 0
            for group in groups:
                at = lo + (hi-lo)*elapsed/words
                elapsed += sum(len(line.split()) for line in group)
                until = lo + (hi-lo)*elapsed/words
                a,b = (at-start)/episode.speed,(until-start)/episode.speed
                cues.append(f"Dialogue: 0,{timecode(a)},{timecode(b)},Main,,0,0,0,,"
                            + r"{\pos(540,1670)}" + r"\N".join(group))
    target.write_text("\n".join(cues) + "\n", encoding="utf-8")

def render(episode, source, report, output, season):
    gw, scenes, anchors = read_source(report, episode.chip)
    launch = season == "2026-27" and gw == 14
    start,end = window(episode, anchors, launch)
    frames = round((end-start)*24/episode.speed)
    length = frames/24
    folder = output.parent
    title = episode.title.format(gw=gw)
    title_file = folder / f"{episode.key}-title.txt"
    title_file.write_text(title.split(": ", 1)[-1] if episode.key == "value" else title, encoding="utf-8")
    title_y = 93 if episode.key == "value" else 70
    title_prefix = (f"drawtext=fontfile={FONT}:text='VALUE BOARD':x=(w-tw)/2:y=52:"
                    "fontsize=28:fontcolor=0xf6e7b2,") if episode.key == "value" else ""
    subs = folder / f"{episode.key}.ass"
    mute_until = anchors[2] + 2.85 if episode.key == "value" else start
    write_subtitles(subs, scenes, anchors, episode, start, end, mute_until)
    masks = ""
    if episode.rebrand:
        masks = ("drawbox=x=445:y=6:w=1445:h=121:color=0x102634:t=fill,"
                 "drawbox=x=120:y=92:w=325:h=40:color=0x102634:t=fill,")
    if episode.key == "fixtures":
        masks += "drawbox=x=472:y=112:w=835:h=65:color=0x142a42:t=fill,"
    if episode.key in {"captain","plan"}:
        body_last = (anchors[-1]-8-start)/episode.speed
    else:
        body_last = length+1
    scale = "scale=1920:1080:flags=fast_bilinear,"
    filters = [
        f"[0:v]select='lt(floor(n/{episode.speed}),floor((n+1)/{episode.speed}))',setpts=N/(24*TB),"
        + scale + masks + "split=6[bg][left][right][head][foot][complete]",
        "[bg]scale=160:90,crop=50:90,gblur=sigma=7,scale=1080:1920,eq=brightness=-0.23[b0]",
        "[left]crop=1216:864:0:150,scale=944:670[l]",
        "[right]crop=1216:864:704:150,scale=944:670[r]",
        "[head]crop=1920:156:0:0,scale=990:80[h]",
        "[foot]crop=1920:76:0:1004,scale=990:40[f]",
        "[complete]scale=1008:568[c]",
        f"[b0][h]overlay=45:147:enable='lt(t,{body_last})'[b1]",
        f"[b1][l]overlay=68:237:enable='lt(t,{body_last})'[b2]",
        f"[b2][r]overlay=68:920:enable='lt(t,{body_last})'[b3]",
        f"[b3][f]overlay=45:1758:enable='lt(t,{body_last})'[b4]",
        f"[b4][c]overlay=36:570:enable='gte(t,{body_last})'[b5]",
        "[b5]drawbox=x=54:y=41:w=972:h=101:color=0x102634:t=fill,"
        "drawbox=x=70:y=1609:w=940:h=135:color=0x081019@0.92:t=fill,"
        f"{title_prefix}drawtext=fontfile={FONT}:textfile={title_file}:x=(w-tw)/2:y={title_y}:fontsize=37:fontcolor=0xf6e7b2,"
        f"drawtext=fontfile={FONT}:text='@fpl_vortex':x=(w-tw)/2:y=1820:fontsize=39:"
        f"fontcolor=0x78efb4,subtitles={subs},setsar=1[out]",
    ]
    mute = f"volume=0:enable='lt(t,{mute_until-start:.6f})'," if mute_until > start else ""
    audio = f"{mute}atempo={episode.speed},apad,atrim=duration={length:.8f}"
    picture = folder/f"{episode.key}-picture.mp4"
    soundtrack = folder/f"{episode.key}-audio.m4a"
    print(f"Rendering {episode.key} for GW{gw} from {start:.3f} to {end:.3f} at {episode.speed}x.",flush=True)
    common = ["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-xerror"]
    subprocess.run(common+[
        "-filter_complex_threads","2","-ss",str(start),"-t",str(end-start),"-threads","2",
        "-i",str(source),"-filter_complex",";".join(filters),"-map","[out]","-an",
        "-frames:v",str(frames),"-r","24","-c:v","libx264","-threads","3",
        "-preset","ultrafast","-crf","23","-pix_fmt","yuv420p","-y",str(picture),
    ],check=True,timeout=240)
    subprocess.run(common+[
        "-ss",str(start),"-t",str(end-start),"-i",str(source),"-map","0:a:0","-vn",
        "-af",audio,"-t",f"{length:.8f}","-c:a","aac","-b:a","144k","-ar","48000","-y",str(soundtrack),
    ],check=True,timeout=100)
    subprocess.run(common+[
        "-i",str(picture),"-i",str(soundtrack),"-map","0:v:0","-map","1:a:0",
        "-map_metadata","-1","-map_chapters","-1","-c","copy","-movflags","+faststart","-y",str(output),
    ],check=True,timeout=60)
    metadata=json.loads(subprocess.check_output([
        "ffprobe","-v","error","-show_format","-show_streams","-of","json",str(output),
    ]))
    v,a=metadata["streams"]
    if (int(v["nb_frames"]) != frames or (v["width"],v["height"],v["codec_name"]) != (1080,1920,"h264")
        or a["codec_name"]!="aac" or abs(float(metadata["format"]["duration"])-length)>.05):
        raise ValueError(f"Invalid {episode.key} export")
    print(f"Validated {episode.key}: {length:.3f}s",flush=True)


def gameweek():
    import requests
    response = requests.get(FPL, timeout=25)
    response.raise_for_status()
    now = datetime.now(UTC)
    events=[(parse_time(event["deadline_time"]),int(event["id"])) for event in response.json()["events"]]
    candidates=[item for item in events if item[0]>now]
    if not candidates:
        return None
    deadline,gw=min(candidates)
    fixture_response=requests.get(FIXTURES, params={"event":gw}, timeout=25)
    fixture_response.raise_for_status()
    kicks=[(parse_time(f["kickoff_time"]), f.get("provisional_start_time") is True)
           for f in fixture_response.json() if f["event"]==gw and f.get("kickoff_time")]
    if not kicks or min(kicks)[1]:
        print(f"No confirmed fixture kickoff for GW{gw}.",flush=True)
        return None
    kickoff=min(kicks)[0]
    year=deadline.year if deadline.month>=7 else deadline.year-1
    return gw,f"{year}-{(year+1)%100:02}",kickoff,min(deadline,kickoff-CUTOFF)

def get_source(folder, gw, cutoff, season):
    runs=github_get("actions/workflows/wc-fh.yml/runs?status=success&branch=main&per_page=20").json()["workflow_runs"]
    for run in runs:
        if (season,gw)==("2026-27",14) and run["id"]!=46901354403:
            continue
        age=cutoff-parse_time(run["created_at"])
        if not timedelta() <= age <= timedelta(days=14):
            continue
        response=github_get(f"actions/runs/{run['id']}/artifacts?per_page=40").json()
        assets={a["name"]:a for a in response["artifacts"] if not a["expired"]}
        number=run["run_number"]
        final_asset=assets.get(f"wc-fh-final-{number}")
        report_asset=assets.get(f"wc-fh-reports-{number}")
        if not final_asset or not report_asset:
            continue
        reports=folder/"reports.zip"
        download(report_asset,reports)
        try:
            if any(read_source(reports,chip)[0]!=gw for chip in ("free_hit","wildcard")):
                continue
        except (KeyError,ValueError):
            continue
        final=folder/"final.zip"
        download(final_asset,final)
        files={}
        with ZipFile(final) as archive:
            for chip,label in (("free_hit","Free Hit"),("wildcard","Wildcard")):
                name=f"{chip}_auto/final/{label} Combined Final GW{gw}.mp4"
                if name not in archive.namelist():
                    break
                path=folder/"masters"/f"{chip}.mp4"
                path.parent.mkdir(exist_ok=True)
                with archive.open(name) as source,path.open("wb") as target:
                    shutil.copyfileobj(source,target,1024*1024)
                files[chip]=path
        if len(files)==2:
            print(f"GW{gw} masters verified from WC-FH run {run['id']}.",flush=True)
            return reports,files
    return None

def due_times(cutoff, count, now, after=None):
    # Use New York daytime slots first. Compress the cadence for short midweek windows.
    earliest=max(now+timedelta(minutes=30),cutoff-timedelta(hours=48),after or now)
    local=earliest.astimezone(ET)
    days=[local.date()+timedelta(days=i) for i in range(3)]
    conventional=[datetime.combine(day,datetime.min.time(),ET).replace(hour=h).astimezone(UTC)
                  for day in days for h in (9,12,15,18)]
    slots=[slot for slot in conventional if earliest<=slot<=cutoff-timedelta(minutes=10)]
    if len(slots)>=count:
        return slots[:count]
    start=earliest
    step=min(timedelta(hours=2),(cutoff-timedelta(minutes=10)-start)/max(1,count-1))
    if start>cutoff-timedelta(minutes=10) or step<timedelta(minutes=5):
        return []
    return [(start+i*step).replace(second=0,microsecond=0) for i in range(count)]

def configure_cloud():
    import cloudinary
    cloudinary.config(cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],
                      api_key=os.environ["CLOUDINARY_API_KEY"],
                      api_secret=os.environ["CLOUDINARY_API_SECRET"],secure=True)

def enqueue(channel, episode, season, gw, marker, due, video):
    import cloudinary.api
    import cloudinary.uploader
    from .tiktok_auto import gql
    from cloudinary.exceptions import NotFound
    credits=cloudinary.api.usage().get("credits") or {}
    limit,used=credits.get("limit"),credits.get("usage")
    if not isinstance(limit,(int,float)) or not isinstance(used,(int,float)) or used>=min(20,limit*.8):
        raise RuntimeError("Cloudinary has insufficient verified credit headroom.")
    asset_id=f"fpl-vortex-tiktok/episodes/{season}-gw{gw}-{episode.key}"
    try:
        cloudinary.api.resource(asset_id,resource_type="video")
    except NotFound:
        pass
    else:
        raise RuntimeError(f"{episode.key} already has a reservation. Check Buffer before retrying.")
    asset=cloudinary.uploader.upload(str(video),resource_type="video",public_id=asset_id,overwrite=False,
                                     timeout=100)
    if asset.get("existing"):
        raise RuntimeError(f"{episode.key} already has a reservation.")
    media=asset["secure_url"]
    url=urlparse(media)
    if url.scheme!="https" or url.hostname!="res.cloudinary.com":
        raise RuntimeError("Unexpected video host.")
    caption=f"{episode.title.format(gw=gw)}\n#FPL #GW{gw} #FPLVortex {marker}"
    query=("mutation {createPost(input:{channelId:"+json.dumps(channel)+",text:"+json.dumps(caption)
           +",schedulingType:automatic,mode:customScheduled,dueAt:"+json.dumps(due.isoformat())
           +",metadata:{tiktok:{isAiGenerated:true}},assets:[{video:{url:"+json.dumps(media)
           +",metadata:{thumbnailOffset:0}}}]}){... on PostActionSuccess{post{id status dueAt}} "
           +"... on MutationError{message}}}")
    result=gql(query)["createPost"]
    if not result.get("post"):
        raise RuntimeError(f"Buffer did not accept {episode.key}. Check the queue before retrying.")
    post=result["post"]
    print(f"GW{gw} {episode.key}: Buffer {post['id']} {post['status']} due {post['dueAt']}.",flush=True)
    if post["status"] not in ("scheduled","sending","sent"):
        raise RuntimeError(f"{episode.key} needs attention in Buffer: {post['status']}.")

def post_history(channel):
    from .tiktok_auto import gql
    org = "6b10c7324e7d59d54ca59304"
    after = ""
    for _ in range(40):
        response = gql("query {posts(first:50"+after+",input:{organizationId:"+json.dumps(org)
            +",filter:{channelIds:["+json.dumps(channel)+"]},sort:[{field:createdAt,direction:desc}]})"
            +"{edges{node{id text status dueAt createdAt}} pageInfo{hasNextPage endCursor}}}")["posts"]
        for edge in response["edges"]:
            yield edge["node"]
        if not response["pageInfo"]["hasNextPage"]:
            return
        after = ",after:"+json.dumps(response["pageInfo"]["endCursor"])
    raise RuntimeError("Could not confirm the account's post history.")


def edit_queued_time(post, due):
    from .tiktok_auto import gql
    if due is None and post["status"]=="draft":
        return
    scheduling = (",saveToDraft:true" if due is None else
                  ",saveToDraft:false,mode:customScheduled,dueAt:"+json.dumps(due.isoformat()))
    result=gql("mutation {editPost(input:{id:"+json.dumps(post["id"])+scheduling+"})"
               +"{... on PostActionSuccess{post{id status dueAt}} ... on MutationError{message}}}")["editPost"]
    updated=result.get("post") or {}
    expected="draft" if due is None else "scheduled"
    if updated.get("status")!=expected:
        raise RuntimeError("A scheduled post needs review after a kickoff change.")
    print(f"Updated Buffer {post['id']}: {expected} due {updated.get('dueAt')}.",flush=True)


def publish():
    from .tiktok_auto import destination
    from .tiktok_shorts import publish_once
    event=gameweek()
    if not event:
        return
    gw,season,kickoff,cutoff=event
    print(f"GW{gw} first kickoff {kickoff.isoformat()}, cutoff {cutoff.isoformat()}.",flush=True)
    channel=destination()
    def marker(ep):
        return f"#FPLVortex{season.replace('-','')}GW{gw}{ep.key}"
    known={}
    for post in post_history(channel):
        words=(post.get("text") or "").split()
        if words:
            known.setdefault(words[-1],post)
    errors=[]
    existing_times=[]
    needs_retiming=[]
    for ep in EPISODES:
        post=known.get(marker(ep))
        if post:
            print(f"GW{gw} {ep.key}: existing Buffer {post['id']} {post['status']} due {post.get('dueAt')}.",flush=True)
            if post["status"] in ("error","needs_approval"):
                errors.append(ep.key)
            elif post["status"]=="draft":
                needs_retiming.append(post)
            elif post["status"]=="scheduled" and post.get("dueAt"):
                due=parse_time(post["dueAt"])
                if due>=cutoff:
                    needs_retiming.append(post)
                else:
                    existing_times.append(due)
    if needs_retiming:
        after=max(existing_times)+timedelta(minutes=5) if existing_times else None
        adjusted=due_times(cutoff,len(needs_retiming),datetime.now(UTC),after=after)
        for post,new_due in zip(needs_retiming,adjusted or [None]*len(needs_retiming)):
            edit_queued_time(post,new_due)
        existing_times.extend(adjusted)
    if datetime.now(UTC)>=cutoff-timedelta(minutes=10):
        print("Kickoff cutoff reached. Nothing will be submitted.",flush=True)
        return
    pending=[ep for ep in EPISODES if marker(ep) not in known]
    existing_selection=f"#FPLVortex{season.replace('-','')}GW{gw}"
    if existing_selection not in known and datetime.now(UTC)<cutoff-timedelta(minutes=20):
        try:
            publish_once(publish_before=cutoff)
        except (ValueError,RuntimeError) as error:
            print(f"Player Selection requires attention: {error}",flush=True)
            errors.append("player-selection")
    after=max(existing_times)+timedelta(minutes=5) if existing_times else None
    if pending:
        times=due_times(cutoff,len(pending),datetime.now(UTC),after=after)
        if not times:
            print("No valid times remain before the kickoff cutoff.",flush=True)
            return
        with TemporaryDirectory(prefix="fpl-vortex-episodes-") as temp:
            folder=Path(temp)
            bundle=get_source(folder,gw,cutoff,season)
            if not bundle:
                print(f"Waiting for the matching Free Hit and Wildcard masters for GW{gw}.",flush=True)
                return
            reports,files=bundle
            configure_cloud()
            for ep,due in zip(pending,times):
                try:
                    output=folder/f"{ep.key}.mp4"
                    render(ep,files[ep.chip],reports,output,season)
                    current=gameweek()
                    if current is None or current[:2]!=(gw,season):
                        print("Gameweek changed before scheduling.",flush=True)
                        return
                    if due>=min(cutoff,current[3])-timedelta(minutes=5):
                        print(f"{ep.key} falls outside the updated kickoff cutoff.",flush=True)
                        return
                    if datetime.now(UTC)+timedelta(minutes=3)>=due:
                        print(f"The planned {ep.key} slot is too close. The next check can select a new slot.",flush=True)
                        return
                    enqueue(channel,ep,season,gw,marker(ep),due,output)
                except (ValueError,RuntimeError,subprocess.SubprocessError) as error:
                    print(f"{ep.key} requires attention ({type(error).__name__}): {error}",flush=True)
                    errors.append(ep.key)
    if errors:
        raise RuntimeError("Attention needed for: " + ", ".join(errors))


def cli():
    args=argparse.ArgumentParser()
    args.add_argument("--publish",action="store_true")
    args.add_argument("--reports",type=Path)
    args.add_argument("--free-hit",type=Path)
    args.add_argument("--wildcard",type=Path)
    args.add_argument("--output-dir",type=Path)
    a=args.parse_args()
    if a.publish:
        try:
            publish()
        except (ValueError,RuntimeError) as e:
            raise SystemExit(str(e)) from None
        except Exception as e:
            raise SystemExit(f"FPL Vortex episode pipeline stopped: {type(e).__name__}") from None
    else:
        files={"free_hit":a.free_hit,"wildcard":a.wildcard}
        a.output_dir.mkdir(exist_ok=True)
        for i,episode in enumerate(EPISODES,2):
            target=a.output_dir/f"{i:02}_FPL_VORTEX_GW14_{episode.key}.mp4"
            render(episode,files[episode.chip],a.reports,target,"2026-27")

if __name__=="__main__":
    cli()
