from importlib.util import find_spec

import pytest

from logoify import Format, Source
from tests.test_background import vector_logo
from tests.test_images import original


async def test_metadata_describes_the_capped_png_and_never_carries_its_bytes():
    asset = await original("96.png").to_png(512)
    assert asset.data.startswith(b"\x89PNG")
    assert asset.model_dump(mode="json") == {
        "format": "png",
        "width": 192,
        "height": 192,
        "size": 192,
        "media_type": "image/png",
        "source": "icon",
        "url": "https://example.org/96.png",
        "small": False,
        "traced": False,
        "has_transparency": False,
        "background_decision": "kept",
        "background_removed": False,
    }
    assert "data=" not in repr(asset)


async def test_original_svg_keeps_its_intrinsic_size_and_is_not_traced():
    asset = await original("icon.svg").to_svg()
    assert asset.media_type == "image/svg+xml"
    assert asset.format == Format.SVG
    assert asset.size == 16
    assert not asset.traced


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_reconstructed_svg_is_labeled_and_keeps_the_original_size():
    asset = await original("96.png").to_svg()
    assert asset.traced
    assert asset.size == 96
    assert asset.source == Source.ICON


async def test_low_resolution_reserve_stays_flagged_after_scaling():
    asset = await original("32.png").to_png(512)
    assert asset.small
    assert asset.size == 64


async def test_one_original_yields_separate_assets_for_light_and_dark_slides():
    logo = vector_logo()
    dark = await logo.to_svg(transparent_on="#181A20")
    light = await logo.to_png(transparent_on="#F2F2F2")
    assert dark.has_transparency and dark.background_removed
    assert not light.has_transparency and not light.background_removed
    assert light.background_decision == "insufficient_contrast"
    assert logo.data == vector_logo().data
