"""Command line interface: ``sitecontext <command> [site folder] [options]``."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import Site, SiteError


def cmd_init(a) -> int:
    cfg = {"address": a.address, "radius_m": a.radius}
    if a.center:
        cfg["center"] = [float(v) for v in a.center.split(",")]
    if a.flat:
        cfg["terrain"] = "flat"
    if a.parcels or a.lot:
        cfg["parcels"] = {"source": a.parcels or "la-county"}
        if a.lot:
            cfg["parcels"]["lot_id"] = a.lot
    Site.create(a.site, **cfg)
    print(f"wrote {a.site}/site.json - next: sitecontext fetch {a.site}")
    return 0


def cmd_fetch(a) -> int:
    from .fetch import fetch

    fetch(Site.load(a.site), refresh=a.refresh)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sitecontext",
        description="3D site context for a building model from open data (OSM, county parcels, USGS terrain).",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")

    s = sub.add_parser("init", help="create a site folder with site.json")
    s.add_argument("site", help="site folder to create")
    s.add_argument("--address", help="street address (geocoded with OpenStreetMap Nominatim)")
    s.add_argument("--center", help="lat,lon instead of geocoding")
    s.add_argument("--radius", type=float, default=300.0, help="context radius in metres (default 300)")
    s.add_argument("--flat", action="store_true", help="no terrain download (outside the US)")
    s.add_argument("--parcels", help="parcel source preset (e.g. la-county); other counties: edit site.json")
    s.add_argument("--lot", help="parcel id of the site itself")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("fetch", help="download OSM, parcels, terrain and geoid data")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("--refresh", action="store_true", help="download again even if files exist")
    s.set_defaults(func=cmd_fetch)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if args.command == "init" and not (args.address or args.center):
        parser.error("init needs --address or --center")
    try:
        return args.func(args)
    except SiteError as ex:
        print(f"sitecontext: {ex}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
