import re
from typing import NamedTuple
from xml.etree import ElementTree

import resvg_py

_FORBIDDEN = {
    "script",
    "image",
    "feimage",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "audio",
    "video",
    "animate",
    "animatetransform",
    "animatemotion",
    "set",
    "filter",
}
_NAMESPACE = "{http://www.w3.org/2000/svg}"


class SvgSize(NamedTuple):
    width: int
    height: int


def inspect_svg(data: bytes) -> SvgSize:
    if len(data) > 512 * 1024:
        raise ValueError("SVG too large")
    text = data.decode("utf-8-sig")
    if re.search(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet|@import|\\", text, re.I):
        raise ValueError("Unsafe SVG")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid SVG") from exc
    if root.tag != _NAMESPACE + "svg":
        raise ValueError("Expected SVG")
    for node in root.iter():
        _validate(node)
    view = root.get("viewBox", "").replace(",", " ").split()
    width, height = view[2:] if len(view) == 4 else ("300", "150")
    return SvgSize(
        _length(root.get("width"), width), _length(root.get("height"), height)
    )


def render_svg(data: bytes, size: int) -> bytes:
    return resvg_py.svg_to_bytes(
        svg_string=data.decode("utf-8-sig"),
        width=size,
        height=size,
        skip_system_fonts=True,
    )


def _length(length: str | None, fallback: str) -> int:
    if length is None or length.endswith("%"):
        length = fallback
    pixels = round(float(length.removesuffix("px")))
    if not 0 < pixels <= 65536:
        raise ValueError("Invalid SVG dimensions")
    return pixels


def _validate(node: ElementTree.Element) -> None:
    if node.tag.removeprefix(_NAMESPACE).lower() in _FORBIDDEN:
        raise ValueError("Active SVG content")
    for key, value in node.attrib.items():
        name = key.split("}")[-1].lower()
        if name.startswith("on") or name == "base":
            raise ValueError("Unsafe SVG attribute")
        if name in {"href", "src"} and not value.strip().startswith("#"):
            raise ValueError("External SVG reference")
        _check_css(value)
    if node.text:
        _check_css(node.text)


def _check_css(value: str) -> None:
    if re.search(r"""url\s*\((?!\s*['"]?#)|@import|\\|/\*""", value, re.I):
        raise ValueError("Unsafe SVG style")
