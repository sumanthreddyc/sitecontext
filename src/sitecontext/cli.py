"""Command line interface: ``sitecontext <command> [site folder] [options]``."""

from __future__ import annotations

import argparse
import sys

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sitecontext",
        description="3D site context for a building model from open data (OSM, county parcels, USGS terrain).",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_subparsers(dest="command", metavar="<command>")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
