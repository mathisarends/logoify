import asyncio
import sys
from datetime import timedelta
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from logoify import Logoify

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


async def _main() -> None:
    directory = Path(".live")
    await asyncio.to_thread(directory.mkdir, exist_ok=True)
    sheet = Image.new("RGB", (960, 820), "#eeeeee")
    draw = ImageDraw.Draw(sheet)
    count = 0
    async with Logoify(cache_dir=directory / "cache", cache_ttl=timedelta(0)) as client:
        async for result in client.find_many(_DOMAINS, concurrency=6):
            index = _DOMAINS.index(result.domain)
            x, y = index % 6 * 160, index // 6 * 164
            draw.text((x + 8, y + 128), result.domain, fill="black")
            if result.logo is None:
                sys.stdout.write(f"{result.domain} {result.error!r}\n")
                continue
            logo = result.logo
            png = await logo.to_png(256)
            with Image.open(BytesIO(png)) as image:
                tile = image.convert("RGBA").resize((108, 108))
                sheet.paste(tile, (x + 26, y + 12), tile)
            draw.text(
                (x + 8, y + 143),
                f"{logo.source} {logo.size} {logo.format}",
                fill="#465565",
            )
            sys.stdout.write(f"{result.domain} {logo.source} {logo.size} {logo.url}\n")
            count += 1
    sheet.save(directory / "contact.png")
    sys.stdout.write(f"{count}/{len(_DOMAINS)} rendered\n")


if __name__ == "__main__":
    asyncio.run(_main())
