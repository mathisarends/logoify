import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from logoify.cache import FileCache
from logoify.client import Logoify
from logoify.errors import LogoNotFound, SiteUnreachable
from logoify.images import VectorUnavailable
from logoify.models import RenderedLogo


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Save a website icon and print JSON metadata."
    )
    parser.add_argument("domain")
    parser.add_argument("path", type=Path, help="PNG or vector-only SVG destination")
    parser.add_argument(
        "--transparent-on",
        metavar="COLOR",
        help="Remove a plain background if the mark stays visible on this #RRGGBB",
    )
    parser.add_argument(
        "--size", type=int, default=512, help="Target PNG side in pixels"
    )
    parser.add_argument(
        "--min-size", type=int, help="Enforce a strict minimum raster size"
    )
    parser.add_argument(
        "--no-external", action="store_true", help="Disable Google S2 favicon fallback"
    )
    args = parser.parse_args(argv)
    try:
        path, asset = asyncio.run(_export(args))
    except (
        LogoNotFound,
        SiteUnreachable,
        VectorUnavailable,
        ValueError,
        OSError,
    ) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps({"path": str(path)} | asset.model_dump(mode="json")))
    return 0


async def _export(args: argparse.Namespace) -> tuple[Path, RenderedLogo]:
    suffix = args.path.suffix.lower()
    if suffix not in {".png", ".svg"}:
        raise ValueError("Expected a .png or .svg destination")
    client = Logoify(cache=FileCache(), allow_external=not args.no_external)
    logo = await client.find(args.domain, min_size=args.min_size)
    if suffix == ".svg":
        asset = await logo.to_svg(transparent_on=args.transparent_on)
    else:
        asset = await logo.to_png(args.size, transparent_on=args.transparent_on)
    return await asyncio.to_thread(_write, args.path, asset.data), asset


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path.absolute()
