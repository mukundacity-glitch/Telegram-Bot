"""Independent TikTok publisher; only fresh, confirmed FPL graphics."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from array import array
import wave
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
ET = ZoneInfo("America/New_York")
SLOTS = [(630, "Morning FPL update"), (990, "Transfer and captaincy watch"), (1260, "Daily FPL roundup")]


def dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def current_slot(now):
    local = now.astimezone(ET)
    minute = local.hour * 60 + local.minute
    if local.date().isoformat() == "2026-12-02" and 1335 <= minute < 1380:
        return local.date().isoformat(), "One-time launch edition"
    for start, label in SLOTS:
        if start <= minute < start + 60:
            return local.date().isoformat(), label
    return None


def keys_for(path, row):
    with Image.open(path) as im:
        rgb=im.convert("RGB")
        image_hash=hashlib.sha256(str(rgb.size).encode()+rgb.tobytes()).hexdigest()[:24]
    facts_hash = hashlib.sha256(json.dumps(row["facts"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]
    normalized=re.sub(r"\b\d{1,2} [A-Za-z]{3} 20\d{2}\b", "", row["caption"])
    normalized=re.sub(r"(?<!\w)#[\w]+", "", normalized)
    content_hash=hashlib.sha256(" ".join(normalized.lower().split()).encode()).hexdigest()[:24]
    return {"img-"+image_hash, "facts-"+facts_hash, "copy-"+content_hash}


def select(now, used=frozenset()):
    status = json.loads((ROOT / "state/chatgpt_outbox_status.json").read_text())
    receipts = json.loads((ROOT / "state/chatgpt_deliveries.json").read_text())
    groups = defaultdict(list)
    for name, record in status.items():
        if record.get("status") != "delivered" or not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.json", name):
            continue
        try:
            at = dt(record["at"])
            row = json.loads((ROOT / "outbox" / name).read_text())
            expiry = dt(row["deadline"])
            if not timedelta(0) <= now-at <= timedelta(hours=24) or expiry <= now+timedelta(minutes=10):
                continue
            if not row.get("qa_passed") or not row.get("sources") or row.get("delivery") == "discord-only":
                continue
            if not receipts.get(record["identity"]+":page1", {}).get("delivered"):
                continue
            path = (ROOT / row["images"][0]).resolve()
            if not path.is_relative_to((ROOT / "outbox/assets").resolve()) or path.suffix != ".png" or not path.is_file():
                continue
            lines = [re.sub(r"(?<!\w)#[\w]+", "", s).strip() for s in row["caption"].splitlines()]
            lines = [s for s in lines if s]
            if len(lines) < 2:
                continue
            keys = keys_for(path, row)
            if keys & used:
                continue
            groups[(row["season"], row["gameweek"])].append((at, path, row["title"], lines, expiry, keys))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    for key, cards in sorted(groups.items(), key=lambda kv: max(x[0] for x in kv[1]), reverse=True):
        unique = []
        for item in sorted(cards, key=lambda x: x[0], reverse=True):
            if not any(x[1] == item[1] or x[2] == item[2] or x[5] & item[5] for x in unique):
                unique.append(item)
        if len(unique) >= 4:
            return key[1], unique[:5]
    return None


def gql(query):
    res = requests.post("https://api.buffer.com", json={"query": query},
                        headers={"Authorization": "Bearer "+os.environ["BUFFER_API_KEY"].strip()}, timeout=45)
    if res.status_code != 200:
        raise RuntimeError(f"Buffer HTTP {res.status_code}")
    data = res.json()
    if data.get("errors"):
        raise RuntimeError("Buffer GraphQL rejected request")
    return data["data"]


def destination():
    cid = os.environ["BUFFER_CHANNEL_ID"].strip()
    ch = gql("query {channel(input:{id:"+json.dumps(cid)+"}){id name service isDisconnected isLocked isQueuePaused}}")["channel"]
    if ch["id"] != cid or ch["name"].lower().lstrip("@") != "fpl_vortex" or ch["service"].lower() != "tiktok" or any(ch[k] for k in ("isDisconnected","isLocked","isQueuePaused")):
        raise RuntimeError("Destination is not active FPL VORTEX TikTok")
    return cid


def prior_posts(cid):
    org = "6b10c7324e7d59d54ca59304"
    cursor = ""
    for _ in range(40):
        data = gql("query {posts(first:50"+cursor+",input:{organizationId:"+json.dumps(org)+",filter:{channelIds:["+json.dumps(cid)+"]},sort:[{field:createdAt,direction:desc}]}){edges{node{id text status createdAt}} pageInfo{hasNextPage endCursor}}}")["posts"]
        for edge in data["edges"]:
            yield edge["node"]
        if not data["pageInfo"]["hasNextPage"]:
            return
        cursor = ",after:"+json.dumps(data["pageInfo"]["endCursor"])
    raise RuntimeError("Could not verify full post history")


def wrap(draw, text, size, width, limit, bold=False):
    for n in range(size, 24, -2):
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans"+("-Bold" if bold else "")+".ttf", n)
        lines, line = [], ""
        for word in text.split():
            test = (line+" "+word).strip()
            if draw.textlength(test, font=font)>width and line:
                lines.append(line)
                line=word
            else:
                line=test
        if line:
            lines.append(line)
        if len(lines)<=limit and all(draw.textlength(x,font=font)<=width for x in lines):
            return font,lines
    raise ValueError("Caption exceeds available readable space")


def text_at(draw, text, y, size, limit, color, bold=False):
    font, lines = wrap(draw,text,size,830,limit,bold)
    for line in lines:
        draw.text((80,y),line,font=font,fill=color)
        y += font.size+12


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


def duration(path):
    return float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(path)]))


def spoken(text):
    text = re.sub(r"\bGW(\d+)\b", r"Gameweek \1", text, flags=re.I)
    text = re.sub(r"£(\d+(?:\.\d+)?)m\b", r"\1 million pounds", text, flags=re.I)
    text = re.sub(r"(?<=\d)/90\b", " per ninety", text)
    text = re.sub(r"(?<=\d)\+", " or more", text)
    text = text.replace("•", ". ").replace("·", ". ").replace("&", " and ")
    text = re.sub(r"\bCHE\s*\(A\)", "Chelsea away", text)
    text = re.sub(r"\bFPL\b", "F P L", text)
    text = re.sub(r"\bxG\b", "expected goals", text, flags=re.I)
    return " ".join(text.split())


def timestamp(seconds):
    ms = max(0, round(seconds * 1000))
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def make_music(path, seconds):
    # Original low-volume instrumental pulse; no sampled or third-party music.
    sr=22050
    pcm=array("h")
    beat=60/112
    notes=(110.0,110.0,130.81,98.0)
    for i in range(int(sr*seconds)):
        t=i/sr
        phase=t%beat
        note=notes[int(t/beat)%len(notes)]
        bass=math.sin(2*math.pi*note*t)*math.exp(-5*phase)
        kick=math.sin(2*math.pi*(52*phase+18*(1-math.exp(-18*phase))/18))*math.exp(-25*phase)
        envelope=min(1.0,t/0.35,max(0.0,(seconds-t)/0.6))
        pcm.append(int(1100*envelope*(0.5*bass+0.5*kick)))
    with wave.open(str(path),"wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


async def render(folder, gw, cards, hook):
    import edge_tts
    clips=[]
    scenes=[("GAMEWEEK "+str(gw), None, hook, hook)]
    for _, path, title, lines, _, _ in cards:
        summary = re.sub(r"\s*[·•]\s*model version\s+\S+\.?","",lines[1],flags=re.I).strip()
        if any("not bookmaker odds or guaranteed outcomes" in line.lower() for line in lines):
            summary += ". Model estimates, not guaranteed outcomes."
        speech = spoken(title)+". "+spoken(summary)
        scenes.append((title,path,summary,speech))
    cta="Who is your captain? Comment below and follow FPL Vortex for daily analysis."
    scenes.append(("YOUR NEXT MOVE?",None,"Comment your captain. Follow @fpl_vortex.",cta))
    for i,(title,path,summary,speech) in enumerate(scenes):
        speech=spoken(speech)
        audio=folder/f"voice{i}.mp3"
        boundaries=[]
        async def synth():
            tts=edge_tts.Communicate(speech,"en-GB-RyanNeural",rate="+10%",boundary="WordBoundary")
            with audio.open("wb") as handle:
                async for event in tts.stream():
                    if event["type"]=="audio":
                        handle.write(event["data"])
                    elif event["type"]=="WordBoundary":
                        boundaries.append((event["offset"]/10_000_000,event["duration"]/10_000_000,event["text"]))
        try:
            await asyncio.wait_for(synth(),35)
            if not boundaries:
                raise ValueError("Word timing unavailable")
        except Exception:
            raise RuntimeError("Neural voice or timing unavailable; hold publication")
        length=duration(audio)
        target=5.0 if path is None else 8.0
        speed=max(1.0,length/target)
        if speed>1.55:
            raise ValueError("Narration too long for natural pacing")
        sec=max(target,length/speed+0.15)
        im=Image.new("RGB",(1080,1920),"#071628")
        draw=ImageDraw.Draw(im)
        draw.rectangle((0,0,1080,12),fill="#59dbfc")
        text_at(draw,"FPL VORTEX",135,62,1,"#60dcff",True)
        text_at(draw,f"GW{gw}   |   {i+1}/{len(scenes)}",220,34,1,"#ffffff")
        for n in range(len(scenes)):
            x=80+n*int(820/len(scenes))
            draw.rounded_rectangle((x,286,x+int(790/len(scenes)),298),radius=5,fill="#60dcff" if n<=i else "#24445c")
        text_at(draw,title,345,56,3,"#ffffff",True)
        if path:
            with Image.open(path) as src:
                card=ImageOps.contain(src.convert("RGB"),(850,680),Image.Resampling.LANCZOS)
                im.paste(card,((960-card.width)//2,525+(680-card.height)//2))
            draw.rounded_rectangle((55,1215,925,1510),radius=22,fill="#102e46")
            text_at(draw,summary,1240,48,4,"#ffffff",True)
        else:
            draw.rounded_rectangle((55,650,925,1230),radius=32,fill="#102e46")
            text_at(draw,summary,715,76,6,"#ffffff",True)
        frame=folder/f"frame{i}.png"
        im.save(frame)
        subs=folder/f"subs{i}.srt"
        with subs.open("w",encoding="utf-8") as handle:
            for k in range(0,len(boundaries),3):
                group=boundaries[k:k+3]
                a=group[0][0]/speed
                b=(group[-1][0]+group[-1][1])/speed
                if k+3<len(boundaries):
                    b=min(max(b,boundaries[k+3][0]/speed),sec)
                b=min(sec,max(a+0.05,b))
                if a>=sec:
                    continue
                handle.write(f"{k//3+1}\n{timestamp(a)} --> {timestamp(b)}\n{' '.join(w[2] for w in group)}\n\n")
        clip=folder/f"clip{i}.mp4"
        vf=f"fade=t=in:d=0.12,fade=t=out:st={sec-0.15}:d=0.15,subtitles={subs}:force_style='FontName=DejaVu Sans,FontSize=16,PrimaryColour=&H00FFFFFF,OutlineColour=&H00102030,Outline=2,Alignment=2,MarginV=52,MarginR=42',format=yuv420p"
        run("ffmpeg","-v","error","-y","-loop","1","-framerate","30","-i",str(frame),"-i",str(audio),
            "-t",str(sec),"-vf",vf,
            "-af",f"atempo={speed},apad","-c:v","libx264","-preset","veryfast","-threads","2","-crf","24","-maxrate","1500k","-bufsize","3000k",
            "-c:a","aac","-ar","44100","-ac","2","-b:a","96k","-movflags","+faststart",str(clip))
        clips.append(clip)
    concat=folder/"concat.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in clips))
    joined=folder/"joined.mp4"
    run("ffmpeg","-v","error","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy","-movflags","+faststart",str(joined))
    music=folder/"original-pulse.wav"
    make_music(music,duration(joined))
    out=folder/"fpl-vortex.mp4"
    run("ffmpeg","-v","error","-y","-i",str(joined),"-i",str(music),
        "-filter_complex","[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.9[a]",
        "-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","-b:a","96k","-movflags","+faststart",str(out))
    if not 40<=duration(out)<=60 or out.stat().st_size>18_000_000:
        raise ValueError("Video outside 40–60 second duration or size limit")
    print("Rendered",round(duration(out),1),"seconds with timed speech captions.")
    return out


def main():
    now=datetime.now(timezone.utc)
    slot=current_slot(now)
    if slot is None:
        print("Outside posting window; no post.")
        return
    day,label=slot
    print("Checking correct TikTok destination and source history.")
    cid=destination()
    import cloudinary
    import cloudinary.api
    import cloudinary.uploader
    cloudinary.config(cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],api_key=os.environ["CLOUDINARY_API_KEY"],api_secret=os.environ["CLOUDINARY_API_SECRET"],secure=True)
    used=set()
    cursor=None
    while True:
        options={"resource_type":"video","type":"upload","prefix":"fpl-vortex-tiktok/","tags":True,"max_results":100}
        if cursor: options["next_cursor"]=cursor
        page=cloudinary.api.resources(**options)
        for asset in page["resources"]:
            used.update(t for t in asset.get("tags",[]) if t.startswith(("img-","facts-","copy-")))
        cursor=page.get("next_cursor")
        if not cursor: break
    picked=select(now,used)
    if picked is None:
        print("Not enough fresh, verified graphics; no post.")
        return
    gw,cards=picked
    print("Selected",len(cards),"unused verified graphics for Gameweek",gw)
    prefix=f"FPL VORTEX | {label} | {day}"
    fingerprint=hashlib.sha256("|".join(sorted(x[1].name for x in cards)).encode()).hexdigest()[:12]
    marker=f"Edition: {fingerprint}"
    print("Checking Buffer history for duplicate posts.")
    for post in prior_posts(cid):
        old=post.get("text") or ""
        if old.startswith(prefix) or marker in old:
            print("Slot or identical source set already submitted; no duplicate.")
            return
        if dt(post["createdAt"]) < now-timedelta(days=3):
            break
    hook=f"Before you lock your Gameweek {gw} team, check these {len(cards)} FPL updates"
    caption=(prefix+"\n"+hook+".\n"+"\n".join("• "+x[2]+": "+x[3][1] for x in cards)
             +"\nWho is your captain or next transfer? Follow for daily Fantasy Premier League analysis."
             +f"\n#FPL #GW{gw} #FantasyPremierLeague #FPLTips #FPLVortex #PremierLeague\n{marker}")
    import cloudinary
    import cloudinary.api
    import cloudinary.uploader
    cloudinary.config(cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],api_key=os.environ["CLOUDINARY_API_KEY"],
                      api_secret=os.environ["CLOUDINARY_API_SECRET"],secure=True)
    print("Checking Cloudinary usage headroom.")
    usage=cloudinary.api.usage()
    credits=usage.get("credits") or {}
    used=credits.get("usage")
    limit=credits.get("limit")
    if not isinstance(used,(int,float)) or not isinstance(limit,(int,float)) or limit<=0 or used>=min(20,limit*.8):
        raise RuntimeError("Cannot verify safe Cloudinary free credit headroom")
    public_id="fpl-vortex-tiktok/"+day+"-"+label.split()[0].lower()
    # Reserve each slot by uploading a uniquely named asset with overwrite disabled.
    # If a prior run uploaded it, do not attempt a second mutation after an uncertain result.
    try:
        cloudinary.api.resource(public_id,resource_type="video")
    except cloudinary.exceptions.NotFound:
        pass
    else:
        print("Slot asset already exists; no automatic retry to avoid duplicate posts.")
        return
    with TemporaryDirectory() as tmp:
        print("Generating narrated slides, timed subtitles and original audio bed.")
        video=asyncio.run(render(Path(tmp),gw,cards,hook))
        if min(x[4] for x in cards)<=datetime.now(timezone.utc)+timedelta(minutes=5):
            raise RuntimeError("Source deadline elapsed during render")
        print("Uploading approved video.")
        asset=cloudinary.uploader.upload(str(video),resource_type="video",public_id=public_id,overwrite=False,tags=sorted(set().union(*(x[5] for x in cards))))
        if asset.get("existing"):
            raise RuntimeError("Slot already reserved")
        url=asset["secure_url"]
        print("Submitting one automatic post to Buffer.")
        result=gql("mutation {createPost(input:{channelId:"+json.dumps(cid)+",text:"+json.dumps(caption)+
                   ",schedulingType:automatic,mode:shareNow,metadata:{tiktok:{isAiGenerated:true}},assets:[{video:{url:"+
                   json.dumps(url)+",metadata:{thumbnailOffset:2000}}}]}){... on PostActionSuccess{post{id text status}} ... on MutationError{message}}}")["createPost"]
        if not result.get("post"):
            raise RuntimeError("Buffer did not accept post; no automatic mutation retry.")
        print("Buffer accepted post:",result["post"]["id"],"status:",result["post"]["status"])
        print("TikTok public delivery requires a sent receipt; acceptance is not delivery.")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        # Do not expose provider error strings that could contain credentials.
        print("TikTok pipeline stopped:",type(exc).__name__)
        raise SystemExit(1)
