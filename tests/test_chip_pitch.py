"""Offline controls and provenance; do not dispatch the network model in generic CI."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import zipfile

import pytest
from PIL import Image
from vortex.chip_pitch import SOURCE, check_event, render_pitch

NOW = datetime(2026,12,7,tzinfo=timezone.utc)
BOOT = {"events":[{"id":14,"finished":False,"deadline_time":"2026-12-05T11:00:00Z"},
                  {"id":15,"finished":False,"deadline_time":"2026-12-12T11:00:00Z"}]}

def test_never_use_current_or_past_deadline():
    assert check_event(BOOT, 15, NOW)==15
    with pytest.raises(ValueError):check_event(BOOT,14,NOW)
    with pytest.raises(ValueError):check_event({"events":[]},None,NOW)

def test_unknown_chip_does_not_start_network_or_write(tmp_path):
    with pytest.raises(ValueError):render_pitch("freehit",tmp_path/"unexpected")
    assert not (tmp_path/"unexpected").exists()

def test_packaged_source_and_approved_artwork():
    origin=json.loads((SOURCE/"origin.json").read_text())
    zipped=SOURCE/"production-source.zip"
    assert hashlib.sha256(zipped.read_bytes()).hexdigest()==origin["bundle_sha256"]
    with zipfile.ZipFile(zipped) as z:
        assert not any("/" in p for p in z.namelist())
        for p in origin["files"]:
            raw=z.read(p)
            assert hashlib.sha256(raw).hexdigest()==origin["files"][p]
            compile(raw,p,"exec")
        assert hashlib.sha256(z.read("forecast.py")).hexdigest()==origin["forecast_sha256"]
        for p,size in (("logo1.png",(1362,310)),("pl.png",(640,246))):
            with z.open(p) as f, Image.open(f) as im:
                assert im.format=="PNG" and im.size==size
                im.verify()
        assert b"vortex_upstream_fdr" in z.read("03.py")
        assert b"requests.get(VX_DAY3_MODEL_URL" not in z.read("03.py")
        assert b"def _vx_optimize_squad(" in z.read("14.py")
        assert b"RemotionMasterplanVisual" in z.read("17.py")
        assert b"RemotionFreeHitSquadVisual" in z.read("17.py")
        assert b"publish_private" not in z.read("17.py")
