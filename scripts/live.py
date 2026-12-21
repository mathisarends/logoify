import asyncio
import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageDraw

from logoify import Format, Logo, Logoify

_DOMAINS = [
    "viadee.de",
    "sap.com",
    "siemens.com",
    "bosch.com",
    "bmw.com",
    "mercedes-benz.com",
    "adidas.com",
    "volkswagen.de",
    "telekom.de",
    "allianz.com",
    "deutsche-bank.de",
    "dhl.com",
    "github.com",
    "gitlab.com",
    "microsoft.com",
    "apple.com",
    "google.com",
    "amazon.com",
    "cloudflare.com",
    "stripe.com",
    "shopify.com",
    "figma.com",
    "notion.so",
    "slack.com",
    "atlassian.com",
    "spotify.com",
    "netflix.com",
    "adobe.com",
    "ibm.com",
    "nvidia.com",
]


@dataclass(frozen=True, slots=True)
class _Asset:
    domain: str
    original: Logo
    output: bytes
    preview: bytes
    kind: str

    @property
    def filename(self) -> str:
        suffix = "png" if self.kind == "PNG" else "svg"
        return f"{self.domain}.{suffix}"


async def _main() -> None:
    directory = Path(".live")
    await asyncio.to_thread(directory.mkdir, exist_ok=True)
    assets: list[_Asset] = []
    async with Logoify(cache_dir=directory / "cache", cache_ttl=timedelta(0)) as client:
        async for result in client.find_many(_DOMAINS, concurrency=6):
            if result.logo is None:
                sys.stdout.write(f"{result.domain} {result.error!r}\n")
                continue
            logo = result.logo
            asset = await _export(result.domain, logo)
            assets.append(asset)
            sys.stdout.write(
                f"{result.domain} {asset.kind} {logo.source} {logo.size} {logo.url}\n"
            )
    await asyncio.to_thread(_write, directory, assets)
    counts = Counter(asset.kind for asset in assets)
    sys.stdout.write(f"{len(assets)}/{len(_DOMAINS)} rendered {dict(counts)}\n")


async def _export(domain: str, logo: Logo) -> _Asset:
    try:
        svg = await logo.to_svg(require_vector=True)
    except ValueError:
        png = await logo.to_png(512)
        return _Asset(domain, logo, png, png, "PNG")
    vector = logo.model_copy(update={"data": svg, "format": Format.SVG})
    preview = await vector.to_png(512)
    kind = "original SVG" if logo.format == Format.SVG else "traced SVG"
    return _Asset(domain, logo, svg, preview, kind)


def _write(directory: Path, assets: list[_Asset]) -> None:
    sheet = Image.new("RGB", (1440, 1350), "#eff1f4")
    draw = ImageDraw.Draw(sheet)
    details = []
    with ZipFile(
        directory / "report-icons.zip", "w", compression=ZIP_DEFLATED
    ) as archive:
        for asset in sorted(assets, key=lambda x: x.domain):
            index = _DOMAINS.index(asset.domain)
            x, y = index % 6 * 240, index // 6 * 270
            with Image.open(BytesIO(asset.preview)) as image:
                tile = image.convert("RGBA").resize(
                    (188, 188), Image.Resampling.LANCZOS
                )
                sheet.paste(tile, (x + 26, y + 12), tile)
            draw.text(
                (x + 120, y + 222),
                asset.domain,
                fill="#0b182c",
                anchor="mm",
                font_size=18,
            )
            logo = asset.original
            label = f"{asset.kind}  /  {logo.source}"
            draw.text(
                (x + 120, y + 246), label, fill="#455770", anchor="mm", font_size=14
            )
            archive.writestr(asset.filename, asset.output)
            details.append(
                {
                    "file": asset.filename,
                    "output": asset.kind,
                    "source": logo.source,
                    "url": logo.url,
                    "format": logo.format,
                    "width": logo.width,
                    "height": logo.height,
                }
            )
        archive.writestr("sources.json", json.dumps(details, indent=2))
    sheet.save(directory / "contact.png")


if __name__ == "__main__":
    asyncio.run(_main())
