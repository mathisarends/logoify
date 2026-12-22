from importlib import import_module
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from logoify import Format, Logo, Source, VectorUnavailable
from logoify.images import inspect_image, render

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("kind", [Format.JPEG, Format.GIF, Format.AVIF])
def test_identify_icon_formats_by_content(kind):
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "navy").save(buffer, format=kind.value.upper())
    info = inspect_image(buffer.getvalue())
    assert info.format == kind
    assert info.width == 96


def original(name: str) -> Logo:
    data = (FIXTURES / name).read_bytes()
    info = inspect_image(data)
    return Logo(
        data=data,
        format=info.format,
        width=info.width,
        height=info.height,
        source=Source.ICON,
        url="https://example.org/" + name,
    )


async def test_svg_renders_at_requested_size_and_keeps_source():
    logo = original("icon.svg")
    assert logo.size == 16
    assert logo.format == Format.SVG
    assert (await logo.to_svg()).data == logo.data
    png = await logo.to_png(384)
    with Image.open(BytesIO(png.data)) as image:
        assert image.size == (384, 384)
        assert image.getpixel((192, 192)) == (32, 69, 250, 255)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("64.png", 128), ("96.png", 192), ("128.png", 512), ("favicon.ico", 512)],
)
async def test_raster_scaling_limit(name, expected):
    png = await original(name).to_png(512)
    assert png.size == expected
    with Image.open(BytesIO(png.data)) as image:
        assert image.size == (expected, expected)


async def test_same_size_ico_frames_prefer_true_color():
    icon = original("depths.ico")
    assert icon.size == 48
    with Image.open(BytesIO((await icon.to_png(512)).data)) as image:
        assert image.size == (96, 96)
        assert image.getpixel((48, 48)) == (10, 170, 75, 255)


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_flat_artwork_becomes_paths():
    svg = await original("128.png").to_svg()
    assert svg.traced
    assert b"<path" in svg.data
    assert b"<image" not in svg.data


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_tracing_does_not_fill_small_transparent_corners():
    image = Image.new("RGBA", (128, 128))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, 127, 127), radius=7, fill="red")
    draw.rectangle((40, 40, 88, 88), fill="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    logo = original("128.png").model_copy(update={"data": buffer.getvalue()})
    for export in (logo.to_png, logo.to_svg):
        result = await export(transparent_on="#F2F2F2")
        assert result.has_transparency
        assert result.background_decision == "already_transparent"


async def test_svg_is_refused_when_only_pixels_are_available():
    with pytest.raises(VectorUnavailable, match="use PNG"):
        await original("16.png").to_svg()


async def test_custom_upscaler_cannot_pass_a_raster_wrapper_off_as_vector():
    def wrapper(data: bytes, *, size: int, output: Format) -> bytes:
        return (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            b'<image href="data:image/png;base64,AAAA"/></svg>'
        )

    with pytest.raises(VectorUnavailable):
        await original("16.png").with_upscaler(wrapper).to_svg()


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
@pytest.mark.parametrize("filename", ["32.png", "64.png"])
async def test_small_flat_icon_gets_scalable_paths_and_keeps_png_limit(filename):
    logo = original(filename)
    svg = await logo.to_svg()
    assert b"viewBox=" in svg.data
    assert b"<path" in svg.data
    assert b"<image" not in svg.data
    with Image.open(BytesIO((await logo.to_png(2048)).data)) as png:
        assert png.size == (2 * logo.size, 2 * logo.size)


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
def test_bad_trace_falls_back_to_lanczos(monkeypatch):
    def wrong_shape(*args):
        return (FIXTURES / "icon.svg").read_text()

    monkeypatch.setattr(import_module("vtracer"), "convert_pixels", wrong_shape)
    data = (FIXTURES / "128.png").read_bytes()
    png = render(data, size=512, output=Format.PNG)
    with Image.open(BytesIO(png)) as image:
        assert image.getpixel((256, 256)) == (255, 221, 51, 255)


async def test_gradient_stays_raster():
    gradient = Image.linear_gradient("L").convert("RGBA")
    buffer = BytesIO()
    gradient.save(buffer, format="PNG")
    logo = original("128.png").model_copy(update={"data": buffer.getvalue()})
    with pytest.raises(VectorUnavailable):
        await logo.to_svg()


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_gradient_on_a_solid_background_keeps_its_shading_in_vector_output():
    image = Image.new("RGBA", (128, 128), "white")
    gradient = (
        Image.linear_gradient("L").resize((64, 64)).point(lambda value: 80 + value // 8)
    )
    image.paste(gradient.convert("RGBA"), (32, 32))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    logo = original("128.png").model_copy(update={"data": buffer.getvalue()})
    svg = await logo.to_svg()
    assert b"<linearGradient" in svg.data
    assert b"<path" in svg.data


@pytest.mark.parametrize(
    "element",
    [
        "<script/>",
        '<image href="file:///secret"/>',
        '<path onload="alert()"/>',
        '<use href="https://other.example/x"/>',
    ],
)
def test_rejects_active_svg(element):
    with pytest.raises(ValueError):
        inspect_image(
            f'<svg xmlns="http://www.w3.org/2000/svg">{element}</svg>'.encode()
        )
