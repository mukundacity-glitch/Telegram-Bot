"""Numbering coverage for 48 active and three reserved historical graphic IDs."""
from PIL import Image
import pytest
from vortex.graphic_numbers import CATALOG, ACTIVE_CATALOG, RESERVED_CATALOG, PRESS_REPORT_KEY, graphic_key, stamp, graphic_label, NUMBERED_CATALOG, NUMBERED_ACTIVE_CATALOG, MIGRATED_REPORT_KEYS, CUTOVER_CATALOG
from vortex.autonomous_schedule import schedule_catalogue
from vortex.schedule import SLOT_HOURS

def test_active_scheduled_editions_cover_catalog_except_reserved_legacy_number():
    regular, dynamic = schedule_catalogue()
    keys = set((*regular, *dynamic))
    assert None not in keys
    assert len(CATALOG) == len(set(CATALOG)) == 51
    assert len(ACTIVE_CATALOG) == 50
    assert RESERVED_CATALOG == {'friday-rotation-planner'}
    assert keys == set(ACTIVE_CATALOG)
    assert keys.isdisjoint(RESERVED_CATALOG)
    assert keys | RESERVED_CATALOG == set(CATALOG)
    assert graphic_key('friday-rotation-planner', 4) is None
    assert graphic_key('striker-watch', 0) is None
    assert graphic_key('goalkeeper-striker-watch', 0) is None
    assert graphic_key('defender-watch', 0) is None
    assert graphic_label('form-minutes-targets') == '3/62'
    assert graphic_label('notebook-xg') == '4/62'
    assert graphic_label('notebook-defcon') == '5/62'
    assert CATALOG[12] == PRESS_REPORT_KEY
    assert CATALOG[15] == "price-prediction"
    assert CATALOG[47] == 'friday-rotation-planner' and CATALOG[50] == 'news-rotation-planner'
    assert graphic_key('gw-key-players', 0) is None
    assert graphic_key('thursday-attacking-zones', 3) is None

@pytest.mark.parametrize("key", sorted(NUMBERED_ACTIVE_CATALOG))
def test_every_catalog_number_is_visible_and_idempotent(key, tmp_path):
    source = tmp_path / "source.png"
    target = tmp_path / "stamped-copy.png"
    Image.new("RGB", (640, 360), "#301030").save(source)
    stamp(source, key, required=True)
    with Image.open(source) as im:
        assert im.size == (640, 360)
        from vortex.graphic_numbers import UPDATED_POSTS, updated_label
        assert im.info["vortex_graphic_number"] == (updated_label(key) if key in UPDATED_POSTS else graphic_label(key))
        # Bright cyan number occupies the reserved header, not the content.
        assert any(g > 200 and b > 200 for r,g,b in im.crop((460, 0, 640, 32)).getdata())
    before = source.read_bytes()
    assert stamp(source, key, target, required=True) == target
    assert source.read_bytes() == target.read_bytes() == before

def test_unregistered_scheduled_graphic_fails_closed(tmp_path):
    source = tmp_path / "unknown.png"
    Image.new("RGB", (640, 360)).save(source)
    with pytest.raises(ValueError, match="No permanent graphic number"):
        stamp(source, "unknown-edition", required=True)


def test_legacy_number_migration_replaces_header_without_rescaling(tmp_path):
    from PIL.PngImagePlugin import PngInfo
    from PIL import ImageChops
    for size in ((1920, 1080), (1080, 1920)):
        path = tmp_path / f'old-{size[0]}.png'
        target = tmp_path / f'new-{size[0]}.png'
        original = Image.new('RGB', size, '#301030')
        from PIL import ImageDraw
        band = max(32, round(min(size) * .045))
        ImageDraw.Draw(original).rectangle((0, band, size[0]-1, size[1]-1), fill='#234567')
        info = PngInfo()
        info.add_text('vortex_graphic_number', '52/53')
        original.save(path, pnginfo=info)
        before = path.read_bytes()
        stamp(path, 'news-rotation-planner', target, required=True)
        assert path.read_bytes() == before
        with Image.open(target) as new:
            assert new.info['vortex_graphic_number'] == '13/32'
            assert new.size == size
            assert ImageChops.difference(new.crop((0, band, *size)), original.crop((0, band, *size))).getbbox() is None


def test_retired_friday_graphic_cannot_be_stamped_for_publication(tmp_path):
    source = tmp_path / "retired.png"
    Image.new("RGB", (640, 360)).save(source)
    with pytest.raises(ValueError, match="No permanent graphic number"):
        stamp(source, "friday-rotation-planner", required=True)
    assert CATALOG.index("friday-rotation-planner") == 47

def test_active_delivery_routes_use_unique_fixed_labels():
    from vortex.daily_cutover import KINDS
    assert set(KINDS) == set(CUTOVER_CATALOG)
    assert len(NUMBERED_CATALOG) == len(set(NUMBERED_CATALOG)) == 62
    assert len(NUMBERED_ACTIVE_CATALOG) == 61
    assert NUMBERED_CATALOG[:51] == CATALOG
    assert [graphic_label(k) for k in (
        'elite', 'friday-rotation-planner', 'news-rotation-planner',
        'most-transferred-in', 'team-decision-desk', MIGRATED_REPORT_KEYS['six_differentials']
    )] == ['1/62', '48/62', '51/62', '52/62', '53/62', '62/62']
    assert graphic_key('team-decision-desk', 0) == graphic_key('team-decision-desk', 5)


def test_refreshed_labels_use_32_and_do_not_renumber_old_catalogue():
    from vortex.graphic_numbers import UPDATED_POSTS, updated_label
    assert [updated_label(key) for key in UPDATED_POSTS] == [f"{n}/32" for n in range(1, 33)]
    assert updated_label("fri-keeper-spotlight") == "27/32"
    assert (updated_label("wildcard-pitch"), updated_label("free-hit-pitch"),
            updated_label("migrated-confirmed-price"), updated_label("price-prediction")) == (
        "9/32", "10/32", "11/32", "12/32"
    )
    assert graphic_label("review") == "11/62"
    assert graphic_label("price-prediction") == "16/62"
