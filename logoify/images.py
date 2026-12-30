from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from statistics import StatisticsError, correlation, fmean
from typing import Protocol, Self

from PIL import IcoImagePlugin, Image, ImageChops, ImageOps, ImageStat

from .background import matches_cutout, remove_background
from .svg import inspect_svg, render_svg
from .vector import trace

_TRANSPARENCY_PROBE = 128
_MIN_SHAPE_MATCH = 0.9
_MAX_COLOR_SHIFT = 40


class Format(StrEnum):
    SVG = "svg"
    PNG = "png"
    ICO = "ico"
    WEBP = "webp"
    JPEG = "jpeg"
    GIF = "gif"
    AVIF = "avif"


@dataclass(frozen=True, slots=True)
class Dimensions:
    format: Format
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Rendering:
    data: bytes
    width: int
    height: int
    has_transparency: bool
    background_decision: str


class VectorUnavailable(Exception):
    def __init__(self) -> None:
        super().__init__(
            "No faithful vector available. Install logoify[vector] or use PNG."
        )

    def __reduce__(self) -> tuple[type[Self], tuple[()]]:
        return type(self), ()


class Upscaler(Protocol):
    """Render a validated original in a worker thread."""

    def __call__(self, data: bytes, *, size: int, output: Format) -> bytes:
        """Return PNG or SVG bytes, or raise VectorUnavailable for an SVG."""


def inspect_image(data: bytes) -> Dimensions:
    if _is_svg(data):
        width, height = inspect_svg(data)
        probe = render_svg(data, 64)
        _decode(probe)
        return Dimensions(Format.SVG, width, height)
    image = _decode(data)
    if image.format is None:
        raise ValueError("Missing image format")
    return Dimensions(Format(image.format.lower()), image.width, image.height)


def matches_icon(reference: bytes, candidate: bytes) -> bool:
    try:
        original = _decode(render(reference, size=32, output=Format.PNG))
        other = _decode(render(candidate, size=32, output=Format.PNG))
    except (OSError, ValueError, RuntimeError):
        return False
    delta = ImageChops.difference(original.convert("RGBa"), other.convert("RGBa"))
    stats = ImageStat.Stat(delta)
    return max(stats.mean) <= 10 and max(stats.rms) <= 32


def matches_mark(reference: bytes, candidate: bytes) -> bool:
    try:
        original = _preview(reference)
        size = max(16, min(32, *original.size))
        first = _on_white(original, size)
        second = _on_white(_preview(candidate), size)
        shape = correlation(first.convert("L").tobytes(), second.convert("L").tobytes())
    except (OSError, ValueError, RuntimeError, StatisticsError):
        return False
    shifts = (
        abs(fmean(a.tobytes()) - fmean(b.tobytes()))
        for a, b in zip(first.split(), second.split(), strict=True)
    )
    return shape >= _MIN_SHAPE_MATCH and max(shifts) <= _MAX_COLOR_SHIFT


def render_output(
    data: bytes,
    upscaler: Upscaler,
    *,
    size: int,
    output: Format,
    transparent_on: str | None,
) -> Rendering:
    decision = "kept"
    if transparent_on is not None:
        prepared, decision = remove_background(
            _preview(data), data, svg=_is_svg(data), transparent_on=transparent_on
        )
        if decision == "removed":
            cutout = _cutout(
                prepared,
                upscaler,
                size=size,
                output=output,
                transparent_on=transparent_on,
            )
            if cutout is not None:
                return _describe(cutout, output, decision)
            decision = "ambiguous_background"
    return _describe(upscaler(data, size=size, output=output), output, decision)


def render(data: bytes, *, size: int, output: Format) -> bytes:
    if not 1 <= size <= 4096:
        raise ValueError("Expected size between 1 and 4096")
    if _is_svg(data):
        inspect_svg(data)
        if output == Format.SVG:
            return data
        return _png(_decode(render_svg(data, size)), size)
    image = _decode(data)
    pixels = min(image.size)
    if output == Format.SVG or (pixels >= 128 and size > max(image.size)):
        svg = trace(image, allow_gradient=output == Format.SVG)
        if svg is not None:
            if output == Format.SVG:
                return svg
            return render_svg(svg, size)
    if output == Format.SVG:
        raise VectorUnavailable
    if pixels < 128:
        size = min(size, pixels * 2)
    return _png(image, size)


def _cutout(
    prepared: bytes,
    upscaler: Upscaler,
    *,
    size: int,
    output: Format,
    transparent_on: str,
) -> bytes | None:
    try:
        result = upscaler(prepared, size=size, output=output)
    except VectorUnavailable:
        return None
    if output == Format.SVG and not _is_svg(result):
        return None
    try:
        matches = matches_cutout(_preview(prepared), _preview(result), transparent_on)
    except (ValueError, RuntimeError, OSError):
        return None
    return result if matches else None


def _describe(data: bytes, output: Format, decision: str) -> Rendering:
    if output == Format.SVG:
        try:
            width, height = inspect_svg(data)
        except ValueError as exc:
            raise VectorUnavailable from exc
        image = _decode(render_svg(data, _TRANSPARENCY_PROBE))
    else:
        image = _decode(data)
        width, height = image.size
    transparent = image.getchannel("A").getextrema() != (255, 255)
    return Rendering(data, width, height, transparent, decision)


def _preview(data: bytes) -> Image.Image:
    if _is_svg(data):
        inspect_svg(data)
        return _decode(render_svg(data, 512))
    return _decode(data)


def _on_white(image: Image.Image, size: int) -> Image.Image:
    fitted = ImageOps.pad(
        image.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS
    )
    canvas = Image.new("RGBA", fitted.size, "white")
    return Image.alpha_composite(canvas, fitted).convert("RGB")


def _is_svg(data: bytes) -> bool:
    return data.lstrip().startswith((b"<", b"\xef\xbb\xbf"))


def _decode(data: bytes) -> Image.Image:
    try:
        formats = ("PNG", "ICO", "WEBP", "JPEG", "GIF", "AVIF")
        with Image.open(BytesIO(data), formats=formats) as source:
            if isinstance(source, IcoImagePlugin.IcoImageFile):
                decoded = _ico_frame(source)
            else:
                decoded = _rgba(source)
            decoded.format = source.format
            return decoded
    except Image.DecompressionBombError as exc:
        raise ValueError("Oversized icon") from exc
    except (IndexError, EOFError) as exc:
        raise ValueError("Truncated icon") from exc


def _ico_frame(source: IcoImagePlugin.IcoImageFile) -> Image.Image:
    frames = source.ico.entry
    if len(frames) > 128:
        raise ValueError("Too many ICO frames")
    order = sorted(
        range(len(frames)),
        key=lambda i: (min(frames[i].dim), frames[i].color_depth),
        reverse=True,
    )
    for index in order:
        try:
            with source.ico.frame(index) as frame:
                return _rgba(frame)
        except (ValueError, OSError, SyntaxError):
            continue
    raise ValueError("No readable ICO frame")


def _rgba(image: Image.Image) -> Image.Image:
    if max(image.size) > 4096:
        raise ValueError("Icon dimensions too large")
    rgba = image.convert("RGBA")
    if not rgba.getbbox():
        raise ValueError("Empty icon")
    return rgba


def _png(image: Image.Image, size: int) -> bytes:
    canvas = ImageOps.pad(image, (size, size), method=Image.Resampling.LANCZOS)
    buffer = BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()
