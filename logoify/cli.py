import argparse
import asyncio
import json
import sys
from pathlib import Path

from logoify.errors import LogoNotFound, SiteUnreachable
from logoify.tool import save_logo


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Save a website icon and print JSON metadata."
    )
    parser.add_argument("domain")
    parser.add_argument("path", type=Path)
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--min-size", type=int, default=64)
    args = parser.parse_args()
    try:
        job = save_logo(args.domain, args.path, size=args.size, min_size=args.min_size)
        saved = asyncio.run(job)
    except (LogoNotFound, SiteUnreachable, ValueError, OSError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return 1
    print(saved.model_dump_json())
    return 0
