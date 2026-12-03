"""Render and publish one WC-FH player-selection video per FPL gameweek."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import sleep
import textwrap
from urllib.parse import urlparse
from zipfile import ZipFile


SOURCE = "mukundacity-glitch/FPL-VORTEX-YOUTUBE-POST"
FPL = "https://fantasy.premierleague.com/api/bootstrap-static/"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
DURATION = 120

def source_details(report):
    with ZipFile(report) as archive:
        audit = json.loads(archive.read("analysis/free_hit_auto_media_audit.json"))
        scenes = json.loads(archive.read("analysis/free_hit_auto_scene_manifest.json"))
    scene, following = next((s, scenes[i + 1]) for i, s in enumerate(scenes[:-1])
                            if s.get("visual_type") == "fixture_heatmap"
                            and any(x["segment_id"] == "deployment" for x in s["narration_timeline"]))
    opening = audit["opening_duration"]
    return scene, opening + scene["start_seconds"], opening + following["start_seconds"]

def timecode(seconds):
    h, rest = divmod(round(seconds * 100), 360000)
    m, rest = divmod(rest, 6000)
    s, f = divmod(rest, 100)
    return f"{h}:{m:02}:{s:02}.{f:02}"

def subtitles(path, scene, origin, start, end, audio_stop, speed):
    rows = ["""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00091622,&H00091622,-1,0,0,0,100,100,0,0,1,2,0,5,110,110,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""]
    for cue in scene["narration_timeline"]:
        sentence = cue["narration_text"]
        if cue["segment_id"] == "deployment":
            sentence = sentence.split(". ", 1)[0] + "."
        if re.search(r"\bfree[ -]?hit\b", sentence, re.I):
            continue
        lines = textwrap.wrap(sentence, width=35, break_long_words=False, break_on_hyphens=False)
        groups = [lines[i:i + 2] for i in range(0, len(lines), 2)]
        length = len(sentence.split())
        if not length:
            continue
        first = origin + cue["start"]
        last = min(origin + cue["end"], audio_stop)
        elapsed = 0
        for group in groups:
            lo = first + (last - first) * elapsed / length
            elapsed += sum(len(line.split()) for line in group)
            hi = first + (last - first) * elapsed / length
            a, b = (max(lo, start) - start) / speed, (min(hi, end) - start) / speed
            if b > a + 0.06:
                rows.append(f"Dialogue: 0,{timecode(a)},{timecode(b)},Main,,0,0,0,,"
                            + r"{\pos(540,1670)}" + r"\N".join(group))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")

def render(video, report, output, season=None):
    scene, origin, next_scene = source_details(report)
    gw = int(scene["gameweek"])
    launch = gw == 14 and season in (None, "2026-27")
    start = 37.0 if launch else origin + 3.325
    end = 355.0 if launch else next_scene
    if not origin <= start < next_scene or end - start < DURATION:
        raise ValueError("Source does not contain a usable player-selection segment")
    speed = (end - start) / DURATION
    cues = scene["narration_timeline"]
    deploy = next(c for c in cues if c["segment_id"] == "deployment")
    # The recap ends with the shortlist count. The next sentence introduces a chip-specific squad.
    recap_start = origin + deploy["start"]
    audio_stop = recap_start + 3.52
    folder = output.parent
    ass = folder / "selection.ass"
    subtitles(ass, scene, origin, start, end, audio_stop, speed)
    recap = (origin + deploy["start"] - start - 3.0) / speed
    initial = (origin + cues[0]["end"] - start) / speed
    final_slide = (next_scene - start - 0.55) / speed
    label_enable = f"lt(t,{initial:.5f})+gte(t,{recap:.5f})"
    last_enable = f"gte(t,{final_slide:.5f})"
    filters = [
        f"[0:v]select='lt(floor(n/{speed:.10f}),floor((n+1)/{speed:.10f}))',setpts=N/(24*TB),"
        "scale=1920:1080:flags=fast_bilinear,"
        "drawbox=x=150:y=92:w=470:h=37:color=0x102634:t=fill,"
        f"drawbox=x=1347:y=255:w=465:h=52:color=0x0d2231:t=fill:enable='lt(t,{final_slide:.5f})*({label_enable})',"
        f"drawbox=x=1340:y=824:w=540:h=128:color=0x0d2231:t=fill:enable='between(t,{recap:.5f},{final_slide:.5f})',"
        f"drawbox=x=1065:y=36:w=691:h=62:color=0x102634:t=fill:enable='{last_enable}',"
        f"drawtext=fontfile={FONT}:text='PLAYER SELECTION':x=1355:y=265:fontsize=25:fontcolor=0xf6e7b2:"
        f"enable='lt(t,{final_slide:.5f})*({label_enable})',"
        f"drawtext=fontfile={FONT}:text='STARTING XI':x=1380:y=52:fontsize=40:fontcolor=white:"
        f"enable='{last_enable}',split=5[background][left][right][header][footer]",
        "[background]scale=160:90,crop=50:90,gblur=sigma=7,scale=1080:1920,eq=brightness=-0.24[bg]",
        "[left]crop=1216:864:0:150,scale=944:670[leftp]",
        "[right]crop=1216:864:704:150,scale=944:670[rightp]",
        "[header]crop=1920:156:0:0,scale=990:80[head]",
        "[footer]crop=1920:76:0:1004,scale=990:40[foot]",
        "[bg][head]overlay=45:147[b1]",
        "[b1][leftp]overlay=68:237[b2]",
        "[b2][rightp]overlay=68:920[b3]",
        "[b3][foot]overlay=45:1758[b4]",
        "[b4]drawbox=x=70:y=1609:w=940:h=135:color=0x081019@0.92:t=fill[b5]",
        f"[b5]drawbox=x=56:y=41:w=968:h=101:color=0x102634:t=fill,"
        f"drawtext=fontfile={FONT}:text='Player Selection for Gameweek {gw}':x=(w-tw)/2:y=65:"
        "fontsize=48:fontcolor=0xf6e7b2,"
        f"drawtext=fontfile={FONT}:text='@fpl_vortex':x=(w-tw)/2:y=1820:fontsize=39:"
        f"fontcolor=0x78efb4,subtitles={ass},setsar=1[out]",
    ]
    # Two pitch-preserving stages avoid the dropped samples FFmpeg can introduce above 2x.
    audio = (f"afade=t=out:st={audio_stop-start-0.10:.5f}:d=0.10,"
             f"volume=0:enable='gte(t,{audio_stop-start:.5f})',"
             f"atempo=2,atempo={speed/2:.10f},apad,atrim=duration=120")
    picture = folder / "selection-picture.mp4"
    soundtrack = folder / "selection-audio.m4a"
    print(f"Rendering the GW{gw} picture at {speed:.3f}x.", flush=True)
    subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-filter_complex_threads", "2", "-ss", str(start), "-t", str(end-start),
        "-threads", "2", "-i", str(video), "-filter_complex", ";".join(filters),
        "-map", "[out]", "-an", "-frames:v", "2880", "-r", "24",
        "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-y", str(picture),
    ], check=True, timeout=240)
    print("Rendering the time-compressed soundtrack.", flush=True)
    subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-ss", str(start), "-t", str(end-start), "-i", str(video),
        "-map", "0:a:0", "-vn", "-af", audio, "-t", str(DURATION),
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-y", str(soundtrack),
    ], check=True, timeout=120)
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(picture),
        "-i", str(soundtrack), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
        "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
        "-y", str(output),
    ], check=True, timeout=60)
    validate(output)
    return gw

def validate(path):
    result = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                      "-show_format", "-of", "json", str(path)])
    data = json.loads(result)
    video, audio = data["streams"]
    if (float(data["format"]["duration"]) != 120.0 or int(video["nb_frames"]) != 2880
            or (video["width"], video["height"], video["codec_name"]) != (1080, 1920, "h264")
            or audio["codec_name"] != "aac"):
        raise ValueError("Player Selection export failed the 2:00 vertical video check")

def upcoming():
    import requests
    response = requests.get(FPL, timeout=20)
    response.raise_for_status()
    now = datetime.now(timezone.utc)
    events = [(parse_time(event["deadline_time"]), int(event["id"]))
              for event in response.json()["events"]]
    pending = [(deadline, gw) for deadline, gw in events if deadline > now]
    if not pending:
        return None
    deadline, gw = min(pending)
    year = deadline.year if deadline.month >= 7 else deadline.year - 1
    return deadline, gw, f"{year}-{(year + 1) % 100:02}"


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def github_get(path, stream=False):
    import requests
    url = f"https://api.github.com/repos/{SOURCE}/{path}"
    headers = {"Accept": "application/vnd.github+json",
               "Authorization": "Bearer " + os.environ["GH_TOKEN"]}
    response = requests.get(url, headers=headers, stream=stream, timeout=(10, 45))
    if response.status_code in (401, 403, 404):
        response.close()
        response = requests.get(url, stream=stream, timeout=(10, 45))
    response.raise_for_status()
    return response


def download(artifact, path):
    import hashlib
    limit = 900_000_000
    if not 0 < artifact["size_in_bytes"] <= limit:
        raise ValueError("Source artifact exceeds the permitted size")
    size, digest = 0, hashlib.sha256()
    with github_get(f"actions/artifacts/{artifact['id']}/zip", stream=True) as response:
        with path.open("wb") as target:
            for chunk in response.iter_content(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("Artifact exceeded the download limit")
                target.write(chunk)
                digest.update(chunk)
    expected = artifact.get("digest")
    if expected and expected != "sha256:" + digest.hexdigest():
        raise ValueError("Artifact integrity check failed")


def find_source(folder, gw, deadline, season):
    runs = github_get("actions/workflows/wc-fh.yml/runs?status=success&branch=main&per_page=12").json()["workflow_runs"]
    for run in runs:
        if (season, gw) == ("2026-27", 14) and run["id"] != 46901354403:
            continue
        age = deadline - parse_time(run["created_at"])
        if not 0 <= age.total_seconds() <= 14 * 86400:
            continue
        assets = github_get(f"actions/runs/{run['id']}/artifacts?per_page=40").json()["artifacts"]
        assets = {a["name"]: a for a in assets if not a["expired"]}
        no = run["run_number"]
        reports = assets.get(f"wc-fh-reports-{no}")
        final = assets.get(f"wc-fh-final-{no}")
        if not reports or not final:
            continue
        report_path = folder / "reports.zip"
        download(reports, report_path)
        try:
            scene, _, _ = source_details(report_path)
        except (KeyError, StopIteration):
            continue
        if int(scene["gameweek"]) != gw:
            continue
        final_path = folder / "final.zip"
        download(final, final_path)
        with ZipFile(final_path) as archive:
            members = [name for name in archive.namelist()
                       if re.fullmatch(rf"free_hit_auto/final/Free Hit Combined Final GW0?{gw}\.mp4", name, re.I)]
            if len(members) != 1:
                continue
            source = folder / "source.mp4"
            with archive.open(members[0]) as origin, source.open("wb") as target:
                shutil.copyfileobj(origin, target, 1024 * 1024)
        print(f"GW{gw} matched verified WC-FH run {run['id']}.", flush=True)
        return source, report_path
    return None


def publish_once(publish_before=None):
    import cloudinary
    import cloudinary.api
    import cloudinary.uploader
    from vortex.tiktok_auto import destination, gql, prior_posts

    event = upcoming()
    if event is None:
        print("No upcoming FPL gameweek is available.")
        return
    deadline, gw, season = event
    channel = destination()
    title = f"Player Selection for Gameweek {gw}"
    marker = f"#FPLVortex{season.replace('-', '')}GW{gw}"
    old = next((post for post in prior_posts(channel)
                if marker in (post.get("text") or "")), None)
    if old:
        status = old["status"]
        print(f"Existing GW{gw} Buffer post {old['id']} has status {status}.")
        if status == "error":
            raise RuntimeError("Buffer reported a delivery error. Review the existing post.")
        return
    with TemporaryDirectory(prefix="fpl-player-selection-") as temp:
        folder = Path(temp)
        source = find_source(folder, gw, deadline, season)
        if source is None:
            print(f"Waiting for the official WC-FH export for GW{gw}.")
            return
        video = folder / "player-selection.mp4"
        if render(*source, video, season=season) != gw or upcoming() != event:
            print("The next gameweek changed while rendering. Nothing was submitted.")
            return
        if publish_before and datetime.now(timezone.utc) >= publish_before - timedelta(minutes=5):
            print("The posting cutoff is too close to publish Player Selection.", flush=True)
            return
        cloudinary.config(cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],
                          api_key=os.environ["CLOUDINARY_API_KEY"],
                          api_secret=os.environ["CLOUDINARY_API_SECRET"], secure=True)
        credits = cloudinary.api.usage().get("credits") or {}
        limit, used = credits.get("limit"), credits.get("usage")
        if not isinstance(limit, (float, int)) or not isinstance(used, (float, int)) or used >= min(20, limit * .8):
            raise RuntimeError("Cloudinary usage could not be verified within available credits")
        asset_id = f"fpl-vortex-tiktok/player-selection/{season}-gw{gw}"
        try:
            cloudinary.api.resource(asset_id, resource_type="video")
        except cloudinary.exceptions.NotFound:
            pass
        else:
            raise RuntimeError("An earlier attempt reserved this post. Check Buffer before retrying.")
        asset = cloudinary.uploader.upload(str(video), resource_type="video",
                                           public_id=asset_id, overwrite=False)
        if asset.get("existing"):
            raise RuntimeError("An earlier attempt reserved this post.")
        url = asset["secure_url"]
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "res.cloudinary.com":
            raise RuntimeError("Unexpected Cloudinary asset URL")
        caption = (title + "\nFixture targets, player options and captaincy for GW"
                   + str(gw) + ".\n#FPL #FPLTips #GW" + str(gw) + " " + marker)
        query = ("mutation {createPost(input:{channelId:" + json.dumps(channel)
                 + ",text:" + json.dumps(caption)
                 + ",schedulingType:automatic,mode:shareNow,metadata:{tiktok:{isAiGenerated:true}},assets:[{video:{url:"
                 + json.dumps(url) + ",metadata:{thumbnailOffset:0}}}]})"
                 + "{... on PostActionSuccess{post{id status}} ... on MutationError{message}}}")
        if publish_before and datetime.now(timezone.utc) >= publish_before - timedelta(minutes=2):
            raise RuntimeError("Player Selection reached the posting cutoff during upload.")
        result = gql(query)["createPost"]
        if not result.get("post"):
            raise RuntimeError("Buffer did not accept the post. Review Buffer before retrying.")
        post_id = result["post"]["id"]
        print(f"Buffer accepted GW{gw} post {post_id}: {result['post']['status']}.", flush=True)
        for _ in range(9):
            post = next((p for p in prior_posts(channel) if p["id"] == post_id), None)
            if post and post["status"] in ("sent", "error"):
                print(f"Buffer delivery status for {post_id}: {post['status']}.", flush=True)
                if post["status"] == "error":
                    raise RuntimeError("Buffer reported a TikTok delivery error.")
                return
            sleep(10)
        print("Buffer delivery has not been confirmed yet. The next check will read the existing post.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--reports", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.publish:
        try:
            publish_once()
        except (RuntimeError, ValueError) as error:
            raise SystemExit(str(error)) from None
        except Exception as error:
            raise SystemExit(f"Player Selection stopped: {type(error).__name__}") from None
    elif not (args.source and args.reports and args.output):
        parser.error("provide --source, --reports and --output for local rendering")
    else:
        print("Rendered Gameweek", render(args.source, args.reports, args.output))
