"""Independent TikTok publisher; only fresh, confirmed FPL graphics."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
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
    for start, label in SLOTS:
        if start <= minute < start + 60:
            return local.date().isoformat(), label
    return None


def select(now):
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
            if not timedelta(0) <= now-at <= timedelta(hours=24) or expiry <= now+timedelta(minutes=20):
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
            groups[(row["season"], row["gameweek"])].append((at, path, row["title"], lines, expiry))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    for key, cards in sorted(groups.items(), key=lambda kv: max(x[0] for x in kv[1]), reverse=True):
        unique = []
        for item in sorted(cards, key=lambda x: x[0], reverse=True):
            if not any(x[1] == item[1] or x[2] == item[2] for x in unique):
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


async def render(folder, gw, cards, hook):
    import edge_tts
    clips=[]
    for i, (_, path, title, lines, _) in enumerate(cards):
        # Source wording, without invented predictions.
        summary = " ".join(lines[1:3])
        speech = (hook+". " if i==0 else "")+title+". "+summary
        if i==len(cards)-1:
            speech += " Follow FPL Vortex for more fantasy premier league analysis."
        audio=folder/f"voice{i}.mp3"
        try:
            await asyncio.wait_for(edge_tts.Communicate(speech,"en-GB-RyanNeural",rate="+12%").save(str(audio)),35)
        except Exception:
            wav=folder/f"voice{i}.wav"
            run("espeak-ng","-v","en-gb","-s","170","-w",str(wav),speech)
            audio=wav
        sec=max(5.0,duration(audio)+0.5)
        if sec>28:
            raise ValueError("Scene narration too long")
        im=Image.new("RGB",(1080,1920),"#071628")
        draw=ImageDraw.Draw(im)
        text_at(draw,"FPL VORTEX",160,64,1,"#60dcff",True)
        text_at(draw,f"GW{gw}  |  {i+1}/{len(cards)}",255,36,1,"#ffffff")
        text_at(draw,hook if i==0 else title,335,48,3,"#ffffff",True)
        with Image.open(path) as src:
            card=ImageOps.contain(src.convert("RGB"),(940,890),Image.Resampling.LANCZOS)
            im.paste(card,((1080-card.width)//2,500+(890-card.height)//2))
        draw.rounded_rectangle((55,1390,1000,1730),radius=22,fill="#102e46")
        text_at(draw,summary,1420,40,5,"#ffffff")
        text_at(draw,"Follow @fpl_vortex | Fantasy Premier League",1750,30,2,"#65d9ff")
        frame=folder/f"frame{i}.png"
        im.save(frame)
        clip=folder/f"clip{i}.mp4"
        run("ffmpeg","-v","error","-y","-loop","1","-framerate","30","-i",str(frame),"-i",str(audio),
            "-t",str(sec),"-vf",f"fade=t=in:d=0.15,fade=t=out:st={sec-0.2}:d=0.2,format=yuv420p",
            "-af","apad","-c:v","libx264","-preset","veryfast","-threads","2","-crf","24","-maxrate","1500k","-bufsize","3000k",
            "-c:a","aac","-ar","44100","-ac","2","-b:a","96k","-movflags","+faststart",str(clip))
        clips.append(clip)
    concat=folder/"concat.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in clips))
    out=folder/"fpl-vortex.mp4"
    run("ffmpeg","-v","error","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy","-movflags","+faststart",str(out))
    if not 20<=duration(out)<=140 or out.stat().st_size>18_000_000:
        raise ValueError("Video outside pilot duration or size limit")
    return out


def main():
    now=datetime.now(timezone.utc)
    slot=current_slot(now)
    if slot is None:
        print("Outside posting window; no post.")
        return
    day,label=slot
    picked=select(now)
    if picked is None:
        print("Not enough fresh, verified graphics; no post.")
        return
    gw,cards=picked
    cid=destination()
    prefix=f"FPL VORTEX | {label} | {day}"
    fingerprint=hashlib.sha256("|".join(sorted(x[1].name for x in cards)).encode()).hexdigest()[:12]
    marker=f"Edition: {fingerprint}"
    for post in prior_posts(cid):
        old=post.get("text") or ""
        if old.startswith(prefix) or marker in old:
            print("Slot or identical source set already submitted; no duplicate.")
            return
        if dt(post["createdAt"]) < now-timedelta(days=3):
            break
    hook=f"Planning your GW{gw} FPL transfers? {len(cards)} things to check"
    caption=(prefix+"\n"+hook+".\n"+"\n".join("• "+x[2]+": "+x[3][1] for x in cards)
             +"\nWho is your captain or next transfer? Follow for daily Fantasy Premier League analysis."
             +f"\n#FPL #GW{gw} #FantasyPremierLeague #FPLTips #FPLVortex #PremierLeague\n{marker}")
    import cloudinary
    import cloudinary.api
    import cloudinary.uploader
    cloudinary.config(cloud_name=os.environ["CLOUDINARY_CLOUD_NAME"],api_key=os.environ["CLOUDINARY_API_KEY"],
                      api_secret=os.environ["CLOUDINARY_API_SECRET"],secure=True)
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
        video=asyncio.run(render(Path(tmp),gw,cards,hook))
        if min(x[4] for x in cards)<=datetime.now(timezone.utc)+timedelta(minutes=5):
            raise RuntimeError("Source deadline elapsed during render")
        asset=cloudinary.uploader.upload(str(video),resource_type="video",public_id=public_id,overwrite=False)
        if asset.get("existing"):
            raise RuntimeError("Slot already reserved")
        url=asset["secure_url"]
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
