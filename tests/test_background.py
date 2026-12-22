from importlib.util import find_spec
from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageDraw

from logoify import Format, Logo, Source


def raster(image: Image.Image) -> Logo:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return Logo(
        data=buffer.getvalue(),
        format=Format.PNG,
        width=image.width,
        height=image.height,
        source=Source.ICON,
        url="https://example.org/icon.png",
    )


def ring() -> Image.Image:
    image = Image.new("RGBA", (96, 96), "black")
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 8, 87, 87), outline="white", width=6)
    draw.rectangle((45, 28, 50, 67), fill="white")
    image.putpixel((44, 36), (128, 128, 128, 255))
    return image


def vector_logo(extra: str = "") -> Logo:
    data = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">'
        '<rect width="100%" height="100%" fill="black"/>'
        '<circle cx="48" cy="48" r="36" fill="none" stroke="white" stroke-width="8"/>'
        f"{extra}</svg>"
    )
    return Logo(
        data=data.encode(),
        format=Format.SVG,
        width=96,
        height=96,
        source=Source.ICON,
        url="https://example.org/icon.svg",
    )


async def test_ring_clears_both_sides_and_reverses_antialiasing(tmp_path):
    logo = raster(ring())
    path = await logo.save(
        tmp_path / "ring.png", size=96, background="auto", on_color="#181A20"
    )
    with Image.open(path) as mark:
        assert (
            mark.getchannel("A").getpixel((0, 0))
            == mark.getchannel("A").getpixel((30, 48))
            == 0
        )
        assert mark.getpixel((9, 48)) == (255, 255, 255, 255)
        assert mark.getpixel((44, 36)) == (255, 255, 255, 128)
        restored = Image.alpha_composite(Image.new("RGBA", mark.size, "black"), mark)
        assert not ImageChops.difference(restored, ring()).getbbox(alpha_only=False)
    assert (
        await logo.to_png(96, background="auto", on_color="#111111")
        == path.read_bytes()
    )
    assert await logo.to_png(96) == logo.data


@pytest.mark.parametrize(
    ("color", "decision"),
    [(None, "missing_target"), ("#F2F2F2", "insufficient_contrast")],
)
async def test_missing_or_light_target_retains_white_on_black(color, decision):
    logo = raster(ring())
    result = await logo.render_for_report(background="auto", on_color=color)
    assert result.background_decision == decision
    assert not result.background_removed
    assert not result.has_transparency
    assert result.data == await logo.to_png()
    assert result.data == await logo.to_png(on_color="#111111")


@pytest.mark.parametrize("color", ["white", "#abcdef00", "#fff", "FFFFFF", ""])
async def test_invalid_target_fails_before_replacing_file(tmp_path, color):
    path = tmp_path / "slide.svg"
    path.write_bytes(b"existing")
    with pytest.raises(ValueError, match="on_color"):
        await vector_logo().save(path, background="auto", on_color=color)
    assert path.read_bytes() == b"existing"


async def test_partially_transparent_source_stays_intact():
    source = ring()
    source.putpixel((0, 0), (0, 0, 0, 254))
    logo = raster(source)
    result = await logo.render_for_report(
        size=96, background="auto", on_color="#111111"
    )
    assert result.data == await logo.to_png(96)
    assert result.has_transparency
    assert result.background_decision == "already_transparent"


@pytest.mark.parametrize(
    "kind", ["gradient", "third_color", "border", "plain", "colored", "shadow"]
)
async def test_ambiguous_artwork_is_not_cut_out(kind):
    source = ring()
    draw = ImageDraw.Draw(source)
    if kind == "gradient":
        source.paste(Image.linear_gradient("L").resize((20, 20)), (20, 30))
    elif kind == "third_color":
        draw.ellipse((20, 30, 40, 50), fill="red")
    elif kind == "border":
        source.putpixel((0, 40), (255, 255, 255, 255))
    elif kind == "plain":
        source = Image.new("RGBA", source.size, "black")
    elif kind == "colored":
        source = Image.new("RGBA", source.size, "#0045ab")
        ImageDraw.Draw(source).rectangle((12, 12, 84, 84), fill="white")
    else:
        draw.rectangle((18, 30, 30, 70), fill="#404040")
    logo = raster(source)
    result = await logo.render_for_report(background="auto", on_color="#181A20")
    assert result.background_decision == "ambiguous_background"
    assert result.data == await logo.to_png()


@pytest.mark.parametrize("ink", ["#001e50", "#e20074"])
async def test_dark_blue_and_magenta_on_white_keep_their_colors(ink):
    image = Image.new("RGBA", (96, 96), "white")
    ImageDraw.Draw(image).rectangle((20, 20, 76, 76), fill=ink)
    logo = raster(image)
    with Image.open(
        BytesIO(await logo.to_png(96, background="auto", on_color="#FFFFFF"))
    ) as png:
        assert png.getpixel((48, 48)) == image.getpixel((48, 48))
        assert png.getchannel("A").getpixel((0, 0)) == 0


async def test_vector_removal_preserves_shapes_and_does_not_fill_the_canvas(tmp_path):
    logo = vector_logo()
    light = await logo.to_svg(background="auto", on_color="#F2F2F2")
    assert light == logo.data
    path = await logo.save(tmp_path / "icon.svg", background="auto", on_color="#181A20")
    dark = path.read_bytes()
    assert b"<circle" in dark and b"<rect" not in dark and b"<image" not in dark
    assert b"181A20" not in dark
    png = await logo.to_png(96, background="auto", on_color="#181A20")
    with Image.open(BytesIO(png)) as image:
        assert image.getchannel("A").getpixel((48, 48)) == 0
        assert image.getchannel("A").getpixel((12, 48)) == 255


async def test_vector_with_opaque_interior_does_not_gain_a_black_disk():
    logo = vector_logo('<circle cx="48" cy="48" r="32" fill="black"/>')
    result = await logo.render_for_report(
        vector=True, background="auto", on_color="#111111"
    )
    assert result.data == logo.data
    assert result.background_decision == "ambiguous_background"


async def test_untrusted_svg_cannot_bypass_validation():
    with pytest.raises(ValueError, match="Active SVG"):
        await vector_logo("<script/>").to_svg(background="auto", on_color="#000000")


async def test_tiny_png_cutout_in_svg_is_never_passed_off_as_vector():
    image = Image.new("RGBA", (16, 16), "white")
    ImageDraw.Draw(image).rectangle((4, 4, 11, 11), fill="black")
    logo = raster(image)
    svg = await logo.to_svg(16, background="auto", on_color="#FFFFFF")
    assert b"data:image/png;base64," in svg
    assert svg != await logo.to_svg(16)
    with pytest.raises(ValueError, match="vector"):
        await logo.to_svg(background="auto", on_color="#FFFFFF", require_vector=True)


async def test_post_render_check_rejects_lost_detail():
    logo = raster(ring())
    altered = ring()
    ImageDraw.Draw(altered).rectangle((22, 22, 74, 74), fill="black")
    altered.putalpha(altered.convert("L"))

    def broken(data: bytes, *, size: int, output: Format) -> bytes:
        return data if data == logo.data else raster(altered).data

    result = await logo.with_upscaler(broken).render_for_report(
        background="auto", on_color="#000000"
    )
    assert result.data == logo.data
    assert not result.background_removed


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_cutout_tracing_keeps_holes_and_requires_paths():
    image = ring()
    image.putpixel((44, 36), (0, 0, 0, 255))
    logo = raster(image)
    svg = await logo.to_svg(background="auto", on_color="#181A20", require_vector=True)
    assert b"<path" in svg and b"<image" not in svg
    traced = logo.model_copy(update={"data": svg, "format": Format.SVG})
    with Image.open(BytesIO(await traced.to_png(96))) as preview:
        assert (
            preview.getchannel("A").getpixel((30, 48))
            == preview.getchannel("A").getpixel((0, 0))
            == 0
        )
        assert preview.getchannel("A").getpixel((48, 48)) == 255
