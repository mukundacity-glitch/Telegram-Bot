"""Stage hash-verified report drafts for the existing Telegram publisher."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib
import json
import re
import shutil
import sys

ROOT = Path("delivery_queue")
# Existing Telegram press and breaking news have their own authoritative lanes.
# The press draft still establishes the original protected release sequence.
# Existing settled-gameweek Radar owns the 11:30 slot.
SKIP = {"press", "radar"}


def stamp(value):
    return datetime.fromisoformat(value)


def stage(source, queue=ROOT, now=None):
    now = now or datetime.now(timezone.utc)
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest.get("x_posts") != 0 or manifest.get("mode") != "read_only_draft":
        raise ValueError("Unexpected source manifest")
    queue.mkdir(parents=True, exist_ok=True)
    for folder in queue.iterdir():
        metadata = json.loads((folder / "receipt.json").read_text())
        if stamp(metadata["expires"]) <= now:
            shutil.rmtree(folder)
    count = 0
    for row in manifest["results"]:
        if row["kind"] in SKIP or row.get("status") != "generated" or row.get("release_status") != "reserved":
            continue
        key = row["key"]
        if not re.fullmatch(r"[A-Za-z0-9:_-]+", key):
            raise ValueError("Invalid source key")
        generated = stamp(row["generated_at"])
        due = stamp(row["scheduled_for"])
        expires = min(generated + timedelta(hours=3), stamp(row["cutoff"])) if row["cutoff"] else generated + timedelta(hours=3)
        if expires <= now or due >= expires:
            continue
        files = {}
        for name, expected in row["hashes"].items():
            if Path(name).name != name or not name.endswith((".png", ".txt")):
                raise ValueError("Invalid source file")
            path = source / key.replace(":", "-") / name
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Source hash mismatch")
            files[name] = path
        if not any(n.endswith(".png") for n in files) or not any(n.endswith(".txt") for n in files):
            raise ValueError("Missing graphic or caption")
        folder = queue / hashlib.sha256(key.encode()).hexdigest()
        if folder.exists():
            continue
        folder.mkdir()
        for name, path in files.items():
            shutil.copy2(path, folder / name)
        (folder / "receipt.json").write_text(json.dumps({
            "key": key, "kind": row["kind"], "gameweek": row["gameweek"],
            "content_key": row["content_key"], "generated": generated.isoformat(),
            "due": due.isoformat(), "expires": expires.isoformat(), "hashes": row["hashes"],
        }, sort_keys=True))
        count += 1
    return count


if __name__ == "__main__":
    print("Staged verified Telegram reports:", stage(Path(sys.argv[1])))
