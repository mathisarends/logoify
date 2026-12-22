from importlib.util import find_spec
from io import BytesIO
from itertools import chain
from typing import NamedTuple

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from .svg import render_svg

_tracer = None
if find_spec("vtracer"):
    import vtracer

    _tracer = vtracer


class _RGB(NamedTuple):
    red: int
    green: int
    blue: int


def trace(image: Image.Image, *, allow_gradient: bool) -> bytes | None:
    if _tracer is None or min(image.size) < 32 or max(image.size) > 1024:
        return None
    palette = _palette(image)
    if palette is None:
        return None
    try:
        colors = palette.getpalette()
        if (
            colors is not None
            and len(colors) == 3
            and image.getchannel("A").getextrema() == (255, 255)
        ):
            if not allow_gradient:
                return None
            svg = _gradient(image, _RGB(*colors))
        else:
            svg = _paths(image, palette)
        if svg is not None and _matches(image, svg):
            return svg
    except (ValueError, RuntimeError, OSError):
        return None
    return None


def _gradient(image: Image.Image, background: _RGB) -> bytes | None:
    rgb = image.convert("RGB")
    flat = Image.new("RGB", image.size, background)
    distance = ImageChops.difference(rgb, flat).convert("L")
    peak = ImageStat.Stat(distance).extrema[0][1]
    if peak < 40:
        return None
    alpha = distance.point(lambda value: min(255, round(value * 255 / peak)))
    inner = alpha.point(lambda value: 255 if value > 160 else 0).filter(
        ImageFilter.MinFilter(3)
    )
    bounds = inner.getbbox()
    if bounds is None:
        return None
    _, top, _, bottom = bounds
    band = max(1, (bottom - top) // 6)
    start = _median(rgb, inner, top=top, bottom=top + band)
    end = _median(rgb, inner, top=bottom - band, bottom=bottom)
    mask = Image.new("RGBA", image.size)
    mask.putalpha(alpha)
    palette = Image.new("P", (1, 1))
    palette.putpalette([0, 0, 0])
    paths = _paths(mask, palette, curved=True)
    y1 = (top + band / 2) / image.height
    y2 = (bottom - band / 2) / image.height
    paint = (
        f'<defs><linearGradient id="shade" gradientUnits="userSpaceOnUse" '
        f'x1="0" x2="0" y1="{y1:.2%}" y2="{y2:.2%}">'
        f'<stop stop-color="#{start}"/><stop offset="1" stop-color="#{end}"/>'
        f'</linearGradient></defs><rect width="100%" height="100%" '
        f'fill="#{bytes(background).hex()}"/>'
    )
    shaded = paths.replace(b'fill="#000000"', b'fill="url(#shade)"')
    return shaded.replace(b"<path ", paint.encode() + b"<path ", 1)


def _median(image: Image.Image, mask: Image.Image, *, top: int, bottom: int) -> str:
    box = (0, top, image.width, bottom)
    stats = ImageStat.Stat(image.crop(box), mask.crop(box))
    return bytes(stats.median).hex()


def _paths(image: Image.Image, palette: Image.Image, *, curved: bool = False) -> bytes:
    if _tracer is None:
        raise ValueError("Missing vector extra")
    cleaned = _prepare(image, palette)
    transparent = sum(image.getchannel("A").histogram()[:128])
    margin = 1 if 0 < transparent < image.width * image.height * 0.01 else 0
    canvas = ImageOps.expand(cleaned, margin) if margin else cleaned
    config = (
        _tracer.Config(mode="spline", corner_threshold=50, simplify=0.7, optimize=0)
        if curved
        else _tracer.Config(mode="polygon", simplify=1.5, filter_speckle=3)
    )
    svg: bytes = _tracer.convert_pixels(
        canvas.tobytes(), canvas.width, canvas.height, config
    ).encode()
    viewport = (
        f'viewBox="{margin} {margin} {cleaned.width} {cleaned.height}" '
        f'width="{image.width}" height="{image.height}"'
    )
    dimensions = f'width="{canvas.width}" height="{canvas.height}"'
    return svg.replace(dimensions.encode(), viewport.encode(), 1)


def _palette(image: Image.Image) -> Image.Image | None:
    sample = (
        image.resize((64, 64), Image.Resampling.NEAREST).convert("RGBa").convert("RGBA")
    )
    colors = sample.getcolors(4096)
    if colors is None:
        return None
    common = sorted(colors, key=lambda pair: pair[0], reverse=True)[:16]
    if sum(count for count, _ in common) < 0.83 * 4096:
        return None
    inks: list[_RGB] = []
    for count, pixel in common:
        if not isinstance(pixel, tuple) or count < 0.02 * 4096 or pixel[3] < 240:
            continue
        rgb = _RGB(pixel[0], pixel[1], pixel[2])
        if all(_distance(rgb, ink) >= 20 for ink in inks):
            inks.append(rgb)
    if not inks:
        return None
    palette = Image.new("P", (1, 1))
    channels = bytes(chain.from_iterable(inks))
    palette.putpalette(channels)
    return palette


def _distance(left: _RGB, right: _RGB) -> int:
    return max(abs(a - b) for a, b in zip(left, right, strict=True))


def _prepare(image: Image.Image, palette: Image.Image) -> Image.Image:
    scale = max(1, 576 // max(image.size))
    padded = ImageOps.expand(image, 2)
    large = padded.resize(
        (padded.width * scale, padded.height * scale), Image.Resampling.BICUBIC
    )
    blur = ImageFilter.GaussianBlur(radius=scale * 0.38)
    smooth = large.convert("RGBa").filter(blur).convert("RGBA")
    margin = 2 * scale
    cropped = smooth.crop(
        (margin, margin, smooth.width - margin, smooth.height - margin)
    )
    alpha = cropped.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
    solid = cropped.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE)
    result = solid.convert("RGBA")
    result.putalpha(alpha)
    return result


def _matches(original: Image.Image, svg: bytes) -> bool:
    side = max(original.size)
    png = render_svg(svg, max(side, min(512, 4 * side)))
    with Image.open(BytesIO(png)) as rendered:
        if any(original.getchannel("A").histogram()[:128]) and rendered.convert(
            "RGBA"
        ).getchannel("A").getextrema() == (255, 255):
            return False
        scaled = rendered.resize(original.size, Image.Resampling.LANCZOS)
        delta = ImageChops.difference(original.convert("RGBa"), scaled.convert("RGBa"))
    stats = ImageStat.Stat(delta)
    mean_limit = 4 if min(original.size) < 128 else 3
    return max(stats.mean) <= mean_limit and max(stats.rms) <= 15
