from importlib.util import find_spec
from io import BytesIO

from PIL import Image, ImageChops, ImageStat

from logoify.svg import render_svg

_tracer = None
if find_spec("vtracer"):
    import vtracer

    _tracer = vtracer


def trace(image: Image.Image) -> bytes | None:
    if _tracer is None or max(image.size) > 1024 or not _flat(image):
        return None
    try:
        svg: bytes = _tracer.convert_pixels(
            image.tobytes(), image.width, image.height
        ).encode()
        png = render_svg(svg, max(image.size))
        with Image.open(BytesIO(png)) as rendered:
            if rendered.size == image.size and _matches(image, rendered):
                return svg
    except (ValueError, RuntimeError, OSError):
        return None
    return None


def _flat(image: Image.Image) -> bool:
    sample = image.resize((64, 64), Image.Resampling.NEAREST).convert("RGBa")
    colors = sample.getcolors(4096)
    if colors is None:
        return False
    return sum(sorted((count for count, _ in colors), reverse=True)[:16]) >= 0.9 * 4096


def _matches(original: Image.Image, result: Image.Image) -> bool:
    delta = ImageChops.difference(original.convert("RGBa"), result.convert("RGBa"))
    stats = ImageStat.Stat(delta)
    return max(stats.mean) <= 3 and max(stats.rms) <= 15
