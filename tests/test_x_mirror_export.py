import hashlib
import json
from pathlib import Path

from PIL import Image

from vortex.telegram_copy import fit_copy
from vortex.x_mirror_export import export_confirmed


def graphic(path: Path):
    Image.effect_noise((100, 100), 45).convert("RGB").save(path)
    return path


def row(mid=123, text_id=125, **kw):
    return {"telegram_message_id": mid, "telegram_text_message_id": text_id,
            "telegram_delivery_format": "inline-photo-and-text", "delivered": True,
            "telegram_delivered_at": "2026-12-08T14:00:00+00:00",
            "telegram_verification_source": "telegram-bot-api"} | kw


def test_exports_confirmed_post_and_keeps_caption_and_graphic_separate(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("FPL_X_MIRROR_EXPORT_DIR", str(out))
    p = graphic(tmp_path / "board.png")
    cap = "14/32 | Buy or hold?\n\n#FPL #FPLVortex #FPLCommunity"
    export_confirmed("2026-12-08:mini-league-buy-hold", [p], cap, [row()])
    manifest, = list(out.glob("*/edition.json"))
    m = json.loads(manifest.read_bytes())
    assert m["caption"] == fit_copy(cap)
    assert m["caption_sha256"] == hashlib.sha256(m["caption"].encode()).hexdigest()
    assert m["edition"] == 14 and m["telegram_message_ids"] == [123]
    assert (manifest.parent / "graphic-1.png").read_bytes() == p.read_bytes()
    assert m["graphics"][0]["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
    export_confirmed("2026-12-08:mini-league-buy-hold", [p], "14/32 | different", [row(321)])
    assert json.loads(manifest.read_bytes()) == m


def test_skips_unconfirmed_partial_offline_and_legacy_posts(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("FPL_X_MIRROR_EXPORT_DIR", str(out))
    p = graphic(tmp_path / "board.png")
    for idx, (cap, proof) in enumerate([
        ("14/32 | FPL", row(delivered=False)),
        ("14/32 | FPL", row(text_id=None)),
        ("14/32 | FPL", row(telegram_verification_source="manual")),
        ("63/62 | FPL", row()),
        ("No number", row()),
    ]):
        export_confirmed(f"candidate-{idx}", [p], cap, [proof])
    assert not out.exists()


def test_exports_later_numbered_series(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("FPL_X_MIRROR_EXPORT_DIR", str(out))
    export_confirmed("new-series", [graphic(tmp_path / "board.png")],
                     "33/48 | FPL", [row()])
    manifest, = out.glob("*/edition.json")
    assert json.loads(manifest.read_text())["series_total"] == 48


def test_preserves_album_group_and_exports_nothing_on_io_failure(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("FPL_X_MIRROR_EXPORT_DIR", str(out))
    one, two = (graphic(tmp_path / x) for x in ("p1.png", "p2.png"))
    export_confirmed("album", [one, two], "1/32 | FDR #FPL", [row(1), row(2)])
    manifest, = list(out.glob("*/edition.json"))
    assert json.loads(manifest.read_bytes())["telegram_message_ids"] == [1, 2]
    export_confirmed("missing", [one, tmp_path / "missing.png"], "3/32 | fail closed", [row(1), row(2)])
    assert len(list(out.glob("*/edition.json"))) == 1
