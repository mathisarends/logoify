import asyncio
from pathlib import Path
from struct import unpack_from

from pydantic import BaseModel

from logoify.client import Logoify
from logoify.models import Source


class SavedLogo(BaseModel, frozen=True):
    path: Path
    size: int
    source: Source
    url: str
    small: bool = False


class SavedVector(SavedLogo):
    traced: bool


async def save_logo(
    domain: str,
    path: str | Path,
    *,
    size: int = 512,
    min_size: int | None = None,
    client: Logoify | None = None,
) -> SavedLogo:
    destination = Path(path)
    suffix = destination.suffix.lower()
    if suffix not in {".png", ".svg"}:
        raise ValueError("The report tool expects a .png or .svg destination")
    finder = Logoify() if client is None else client
    logo = await finder.find(domain, min_size=min_size)
    if suffix == ".svg":
        svg = await logo.to_svg(size, require_vector=True)
        saved = await asyncio.to_thread(_write, destination, svg)
        return SavedVector(
            path=saved,
            size=logo.size,
            source=logo.source,
            url=logo.url,
            small=logo.small,
            traced=svg != logo.data,
        )
    png = await logo.to_png(size)
    actual_size = unpack_from(">I", png, 16)[0]
    saved = await asyncio.to_thread(_write, destination, png)
    return SavedLogo(
        path=saved, size=actual_size, source=logo.source, url=logo.url, small=logo.small
    )


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path.absolute()
