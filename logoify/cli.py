import argparse
import asyncio
import json
import sys
from pathlib import Path

from logoify.client import Logoify
from logoify.errors import LogoNotFound, SiteUnreachable
from logoify.tool import save_logo


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Save a website icon and print JSON metadata."
    )
    parser.add_argument("domain")
    parser.add_argument("path", type=Path, help="PNG or vector-only SVG destination")
    parser.add_argument(
        "--size", type=int, default=512, help="Target PNG side in pixels"
    )
    parser.add_argument(
        "--min-size", type=int, help="Enforce a strict minimum raster size"
    )
    parser.add_argument(
        "--no-external", action="store_true", help="Disable Google S2 favicon fallback"
    )
    args = parser.parse_args()
    try:
        client = Logoify(allow_external=not args.no_external)
        job = save_logo(
            args.domain,
            args.path,
            size=args.size,
            min_size=args.min_size,
            client=client,
        )
        saved = asyncio.run(job)
    except (LogoNotFound, SiteUnreachable, ValueError, OSError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(saved.model_dump_json())
    return 0
