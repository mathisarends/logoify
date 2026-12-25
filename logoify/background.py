import re
from dataclasses import dataclass
from io import BytesIO
from typing import NamedTuple
from xml.etree import ElementTree

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from .svg import inspect_svg, render_svg

_SVG = "http://www.w3.org/2000/svg"
_NAMESPACE = "{" + _SVG + "}"
_SHAPES = frozenset(
    _NAMESPACE + name
    for name in (
        "svg",
        "rect",
        "path",
        "circle",
        "ellipse",
        "polygon",
        "g",
        "line",
        "polyline",
    )
)


class _RGB(NamedTuple):
    red: int
    green: int
    blue: int


@dataclass(frozen=True, slots=True)
class _Matte:
    paper: _RGB
    ink: _RGB
    alpha: Image.Image

    def composite(self, color: _RGB) -> Image.Image:
        ink = Image.new("RGB", self.alpha.size, self.ink)
        return Image.composite(ink, Image.new("RGB", ink.size, color), self.alpha)


def remove_background(
    image: Image.Image, data: bytes, *, svg: bool, transparent_on: str
) -> tuple[bytes, str]:
    if not re.fullmatch("#[0-9a-fA-F]{6}", transparent_on):
        raise ValueError("Expected transparent_on in #RRGGBB format")
    target = _RGB(*bytes.fromhex(transparent_on[1:]))
    if image.getchannel("A").getextrema() != (255, 255):
        return data, "already_transparent"
    matte = _separate(image.convert("RGB"))
    if matte is None:
        return data, "ambiguous_background"
    if _contrast(matte.ink, target) < 3:
        return data, "insufficient_contrast"
    if svg:
        candidate = _without_backdrop(data)
        if candidate is None or not _matches(candidate, matte, target):
            return data, "ambiguous_background"
        return candidate, "removed"
    mark = Image.new("RGBA", image.size, matte.ink)
    mark.putalpha(matte.alpha)
    buffer = BytesIO()
    mark.save(buffer, format="PNG")
    return buffer.getvalue(), "removed"


def matches_cutout(original: Image.Image, rendered: Image.Image, on_color: str) -> bool:
    size = min(512, max(original.size), max(rendered.size))
    expected = ImageOps.pad(original, (size, size), method=Image.Resampling.LANCZOS)
    actual = rendered.resize(expected.size, Image.Resampling.LANCZOS)
    alpha = expected.getchannel("A")
    result = actual.getchannel("A")
    if result.getextrema() != (0, 255):
        return False
    excess = ImageChops.subtract(result, alpha.filter(ImageFilter.MaxFilter(3)))
    missing = ImageChops.subtract(alpha.filter(ImageFilter.MinFilter(3)), result)
    if (
        ImageChops.lighter(excess, missing)
        .point(lambda v: 255 if v > 16 else 0)
        .getbbox()
    ):
        return False
    slide = Image.new("RGBA", expected.size, on_color)
    before = Image.alpha_composite(slide, expected)
    after = Image.alpha_composite(slide, actual)
    stats = ImageStat.Stat(ImageChops.difference(before, after))
    return max(stats.mean) <= 4 and max(stats.rms) <= 15


def _separate(rgb: Image.Image) -> _Matte | None:
    if min(rgb.size) < 16 or max(rgb.size) > 1024:
        return None
    corner = rgb.getpixel((0, 0))
    if not isinstance(corner, tuple) or corner not in ((0, 0, 0), (255, 255, 255)):
        return None
    paper = _RGB(*corner)
    mark = ImageChops.difference(rgb, Image.new("RGB", rgb.size, paper))
    if not _has_margin(mark):
        return None
    ink = _solid_ink(rgb, paper)
    if ink is None:
        return None
    channel = max(range(3), key=lambda i: abs(ink[i] - paper[i]))
    base = paper[channel]
    scale = 255 / (ink[channel] - base)
    alpha = rgb.getchannel(channel).point(lambda v: round((v - base) * scale))
    matte = _Matte(paper, ink, alpha)
    if _differs(rgb, matte.composite(paper)) or not _crisp(alpha):
        return None
    return matte


def _has_margin(mark: Image.Image) -> bool:
    bounds = mark.getbbox()
    if bounds is None:
        return False
    left, top, right, bottom = bounds
    return min(left, top) > 0 and right < mark.width and bottom < mark.height


def _solid_ink(rgb: Image.Image, paper: _RGB) -> _RGB | None:
    colors = rgb.getcolors(4096)
    if not colors:
        return None
    count, color = max((n, c) for n, c in colors if c != paper)
    if not isinstance(color, tuple) or count < rgb.width * rgb.height * 0.02:
        return None
    ink = _RGB(*color)
    return ink if _contrast(ink, paper) >= 3 else None


def _crisp(alpha: Image.Image) -> bool:
    soft = alpha.point(lambda v: 255 if 0 < v < 255 else 0)
    low = alpha.filter(ImageFilter.MinFilter(3)).point(lambda v: 255 if v >= 128 else 0)
    high = alpha.filter(ImageFilter.MaxFilter(3)).point(lambda v: 255 if v < 128 else 0)
    interior = ImageChops.lighter(low, high)
    return not ImageChops.multiply(soft, interior).getbbox()


def _contrast(first: _RGB, second: _RGB) -> float:
    a = _luminance(first)
    b = _luminance(second)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _luminance(color: _RGB) -> float:
    r, g, b = map(_linear, color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _linear(v: int) -> float:
    return v / 3294.6 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4


def _without_backdrop(data: bytes) -> bytes | None:
    root = ElementTree.fromstring(data.decode("utf-8-sig"))
    if len(root) < 2 or root[0].tag not in {_NAMESPACE + "rect", _NAMESPACE + "path"}:
        return None
    if any(node.tag not in _SHAPES or "style" in node.attrib for node in root.iter()):
        return None
    if root.findall("*/*/*"):
        return None
    root.remove(root[0])
    for node in root.iter():
        node.tag = node.tag.removeprefix(_NAMESPACE)
    root.set("xmlns", _SVG)
    return ElementTree.tostring(root)


def _matches(data: bytes, matte: _Matte, target: _RGB) -> bool:
    try:
        inspect_svg(data)
        with Image.open(BytesIO(render_svg(data, matte.alpha.width))) as image:
            mark = image.convert("RGBA")
    except (ValueError, RuntimeError, OSError):
        return False
    if _differs(mark.getchannel("A"), matte.alpha):
        return False
    for color in (matte.paper, target):
        slide = Image.new("RGBA", mark.size, color)
        simulated = Image.alpha_composite(slide, mark).convert("RGB")
        if _differs(simulated, matte.composite(color)):
            return False
    return True


def _differs(left: Image.Image, right: Image.Image) -> bool:
    diff = ImageChops.difference(left, right)
    return bool(diff.point(lambda v: 255 if v > 2 else 0).getbbox())
