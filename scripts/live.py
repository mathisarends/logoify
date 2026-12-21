import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

from logoify import Logoify
from scripts.benchmark import regressions, run_sample, sample


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Live website icon integration test")
    parser.add_argument("--wide", action="store_true", help="Include 120 more domains")
    parser.add_argument("--no-external", action="store_true", help="Disable Google S2")
    parser.add_argument("--require-all", action="store_true", help="Fail for any gap")
    parser.add_argument(
        "--baseline", type=Path, help="Compare with a prior results.json"
    )
    args = parser.parse_args()
    directory = Path(".live/wide" if args.wide else ".live")
    groups = sample(wide=args.wide)
    previous: list[dict[str, str | int]] = []
    if args.baseline is not None:
        previous = json.loads(args.baseline.read_text(encoding="utf-8"))
    async with Logoify(
        cache_dir=directory / "cache",
        cache_ttl=timedelta(0),
        allow_external=not args.no_external,
    ) as client:
        rows = await run_sample(client, directory, groups)
    lost = regressions(previous, rows)
    if lost:
        sys.stderr.write(f"Regressions: {', '.join(lost)}\n")
    counts = Counter(row["status"] for row in rows)
    sys.stdout.write(f"{len(rows)} domains: {dict(counts)}\n")
    if counts["error"] or counts["render error"] or lost:
        return 1
    return int(args.require_all and counts["ok"] < len(rows))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
