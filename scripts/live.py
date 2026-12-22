import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import timedelta
from itertools import chain
from pathlib import Path

from logoify import FileCache, HttpFetcher, Logoify
from scripts.backgrounds import audit
from scripts.benchmark import regressions, run_sample, sample


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Live website icon integration test")
    parser.add_argument("--wide", action="store_true", help="Include 120 more domains")
    parser.add_argument(
        "--replay-backgrounds",
        action="store_true",
        help="Test light and dark slides offline from an existing complete sample",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=10,
        metavar="SECONDS",
        help="Total time per fetch, including redirects (1 to 60)",
    )
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument(
        "--no-external", action="store_true", help="Disable external fallbacks"
    )
    sources.add_argument(
        "--supplements",
        action="store_true",
        help="Try manually reviewed sources for gaps and flagged brands",
    )
    parser.add_argument("--require-all", action="store_true", help="Fail for any gap")
    parser.add_argument(
        "--require-coverage",
        action="store_true",
        help="Fail for any missing file, accepting labeled reserves and supplements",
    )
    parser.add_argument(
        "--baseline", type=Path, help="Compare with a prior results.json"
    )
    args = parser.parse_args()
    if not 1 <= args.timeout <= 60:
        parser.error("--timeout must be between 1 and 60 seconds")
    directory = Path(".live/wide" if args.wide else ".live")
    if args.supplements:
        directory = directory / "supplemented"
    groups = sample(wide=args.wide)
    if args.replay_backgrounds:
        sites = list(chain.from_iterable(groups.values()))
        await audit(directory, sites, allow_external=not args.no_external)
        return 0
    previous: list[dict[str, str | int]] = []
    if args.baseline is not None:
        previous = json.loads(args.baseline.read_text(encoding="utf-8"))
    async with (
        Logoify(
            cache=FileCache(directory / "cache", ttl=timedelta(0)),
            fetcher=HttpFetcher(timeout=timedelta(seconds=args.timeout)),
            allow_external=not args.no_external,
        ) as client,
        Logoify(
            cache=FileCache(directory / "verified-cache"),
            fetcher=HttpFetcher(timeout=timedelta(seconds=45)),
            allow_external=args.supplements,
        ) as reviewed,
    ):
        rows = await run_sample(
            client,
            directory,
            groups,
            supplements=reviewed if args.supplements else None,
        )
    lost = regressions(previous, rows)
    if lost:
        sys.stderr.write(f"Regressions: {', '.join(lost)}\n")
    counts = Counter(row["status"] for row in rows)
    sys.stdout.write(f"{len(rows)} domains: {dict(counts)}\n")
    if counts["error"] or counts["render error"] or lost:
        return 1
    if args.require_coverage and any("file" not in row for row in rows):
        return 1
    return int(args.require_all and counts["ok"] < len(rows))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
