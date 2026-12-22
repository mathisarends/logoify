import argparse
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from fastmcp import FastMCP

from logoify.cache import FileCache, MemoryCache
from logoify.client import Logoify

from .tools import LogoTools

_INSTRUCTIONS = """\
Logoify finds company logos by website domain. Work out the domain of a company
yourself. Look at the images from find_logos before you use a logo, above all if
it is marked small. Call save_logos, if available, only when you need files."""


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Serve Logoify to agents over MCP.")
    parser.add_argument(
        "--read-only", action="store_true", help="Offer no tool that writes files"
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        help="Keep originals in this directory instead of in memory",
    )
    parser.add_argument(
        "--no-external", action="store_true", help="Disable Google S2 favicon fallback"
    )
    args = parser.parse_args(argv)
    cache = MemoryCache() if args.cache_dir is None else FileCache(args.cache_dir)
    client = Logoify(cache=cache, allow_external=not args.no_external)
    create_server(client, read_only=args.read_only).run(show_banner=False)


def create_server(client: Logoify, *, read_only: bool = False) -> FastMCP:
    tools = LogoTools(client)
    server = FastMCP("logoify", instructions=_INSTRUCTIONS, version=version("logoify"))
    server.add_tool(tools.find_logos)
    if not read_only:
        server.add_tool(tools.save_logos)
    return server
