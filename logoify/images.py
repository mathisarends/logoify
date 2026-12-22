from base64 import b64decode, b64encode
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from typing import Protocol

from PIL import IcoImagePlugin, Image, ImageChops, ImageOps, ImageStat

from logoify.background import matches_cutout, remove_background
from logoify.svg import inspect_svg, render_svg
from logoify.vector import trace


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


class Upscaler(Protocol):
    """Render a validated original in a worker thread."""

    def __call__(self, data: bytes, *, size: int, output: Format) -> bytes:
        """Return PNG or SVG bytes, respecting the source resolution."""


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


def render_output(
    data: bytes,
    upscaler: Upscaler,
    *,
    size: int,
    output: Format,
    background: str,
    on_color: str | None,
    require_vector: bool,
) -> tuple[bytes, str]:
    if background not in ("keep", "auto"):
        raise ValueError("Expected background='keep' or 'auto'")
    decision = "kept" if background == "keep" else "missing_target"
    if background == "auto" and on_color is not None:
        prepared, decision = remove_background(
            _preview(data), data, svg=_is_svg(data), on_color=on_color
        )
        if decision == "removed":
            result = upscaler(prepared, size=size, output=output)
            if _verified(prepared, result, on_color, require_vector=require_vector):
                return result, decision
            decision = "ambiguous_background"
    result = upscaler(data, size=size, output=output)
    if require_vector:
        try:
            inspect_svg(result)
        except ValueError as exc:
            raise ValueError(
                "No faithful vector available. Install logoify[vector] or use PNG."
            ) from exc
    return result, decision


def has_transparency(data: bytes) -> bool:
    return _preview(data).getchannel("A").getextrema() != (255, 255)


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
    if pixels < 128:
        size = min(size, pixels * 2)
    png = _png(image, size)
    if output == Format.SVG:
        return _embedded(png, size)
    return png


def _verified(
    prepared: bytes, result: bytes, on_color: str, *, require_vector: bool
) -> bool:
    try:
        if require_vector and not _is_svg(result):
            return False
        if (
            not require_vector
            and _is_svg(result)
            and b"data:image/png;base64," in result
        ):
            encoded = result.partition(b"data:image/png;base64,")[2].partition(b'"')[0]
            png = b64decode(encoded, validate=True)
            image = _decode(png)
            if result != _embedded(png, image.width):
                return False
        else:
            image = _preview(result)
        return matches_cutout(_preview(prepared), image, on_color)
    except (ValueError, RuntimeError, OSError):
        return False


def _preview(data: bytes) -> Image.Image:
    if _is_svg(data):
        inspect_svg(data)
        return _decode(render_svg(data, 512))
    return _decode(data)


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


def _embedded(data: bytes, size: int) -> bytes:
    encoded = b64encode(data).decode("ascii")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'xmlns:xlink="http://www.w3.org/1999/xlink">'
        f'<image width="{size}" height="{size}" '
        f'xlink:href="data:image/png;base64,{encoded}"/></svg>'
    ).encode()
