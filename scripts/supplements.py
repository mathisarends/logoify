import asyncio
import json
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageChops, ImageDraw

from logoify import Format, Logo, Logoify


@dataclass(frozen=True, slots=True)
class Supplement:
    url: str
    sha256: str
    reference: str
    description: str
    category: str
    outline: tuple[int, ...] = ()
    path_tail: int = 0
    view_box: str = ""

    async def load(self, client: Logoify) -> Logo:
        logo = await client.verified_icon(self.url, expected_sha256=self.sha256)
        if self.outline:
            return await asyncio.to_thread(_region, logo, self.outline)
        if self.path_tail:
            return await asyncio.to_thread(_symbol, logo, self)
        return logo


def load_supplements() -> dict[str, Supplement]:
    script = Path(__file__)
    path = script.with_name("supplements.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    catalog = {}
    for domain, attributes in data.items():
        catalog[domain] = Supplement(
            url=attributes["url"],
            sha256=attributes["sha256"],
            description=attributes["description"],
            reference=attributes["reference"],
            category=attributes["category"],
            outline=tuple(attributes.get("outline", ())),
            path_tail=attributes.get("path_tail", 0),
            view_box=attributes.get("view_box", ""),
        )
    return catalog


def _region(logo: Logo, outline: tuple[int, ...]) -> Logo:
    with Image.open(BytesIO(logo.data)) as image:
        rgba = image.convert("RGBA")
    mask = Image.new("L", rgba.size)
    drawing = ImageDraw.Draw(mask)
    drawing.polygon(outline, fill=255)
    rgba.putalpha(ImageChops.multiply(rgba.getchannel("A"), mask))
    bounds = rgba.getbbox()
    if bounds is None:
        raise ValueError("Empty mark")
    clipped = rgba.crop(bounds)
    output = BytesIO()
    clipped.save(output, format="PNG")
    return logo.model_copy(
        update={
            "data": output.getvalue(),
            "width": clipped.width,
            "height": clipped.height,
            "format": Format.PNG,
        }
    )


def _symbol(logo: Logo, entry: Supplement) -> Logo:
    if logo.format != Format.SVG:
        raise ValueError("Expected reviewed SVG")
    root = ElementTree.fromstring(logo.data)
    path = root.find(".//{http://www.w3.org/2000/svg}path")
    if path is None:
        raise ValueError("Missing symbol path")
    parts = path.attrib["d"].split("M")
    commands = "M" + "M".join(parts[-entry.path_tail :])
    symbol = ElementTree.Element(
        "svg", xmlns="http://www.w3.org/2000/svg", viewBox=entry.view_box
    )
    ElementTree.SubElement(symbol, "path", d=commands)
    _, _, width, height = entry.view_box.split()
    return logo.model_copy(
        update={
            "data": ElementTree.tostring(symbol),
            "width": round(float(width)),
            "height": round(float(height)),
        }
    )
