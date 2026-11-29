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


def cmd_fit(a) -> int:
    from .fit import WARN_RESIDUAL_M, fit, worst_residual

    reg = fit(Site.load(a.site), hint=a.hint, window=a.window)
    print(f"model +Y bearing {reg['north_bearing_deg']:.3f} deg, anchor {reg['anchor_latlon']}")
    for r in reg["residuals"]:
        print(f"  line {r['line']}: median {r['median_m']:.3f} m, max {r['max_m']:.3f} m")
    if reg.get("next_best_bearing_deg") is not None:
        print(
            f"  next best bearing {reg['next_best_bearing_deg']} deg (a close score there = ambiguous input)"
        )
    if worst_residual(reg) > WARN_RESIDUAL_M:
        print(
            f"WARNING: a line sits more than {WARN_RESIDUAL_M} m off the parcel - check it before using this fit"
        )
        return 1
    return 0


def cmd_register(a) -> int:
    from .fit import register

    reg = register(
        Site.load(a.site),
        a.bearing,
        [float(v) for v in a.anchor.split(",")],
        [float(v) for v in a.at.split(",")],
    )
    print(f"registered: model +Y bearing {reg['north_bearing_deg']} deg, anchor {reg['anchor_latlon']}")
    return 0


def cmd_build(a) -> int:
    from .context import build

    info = build(Site.load(a.site), out=a.output, cut_lot=a.cut_lot)
    g = info["glb"]
    print(
        f"wrote {info['file']}: {info['buildings']} buildings, {info['destroyed_building_pads']} destroyed-building pads, "
        f"{info['roads']} roads, {g['triangles']:,} triangles"
    )
    if not info["registered"]:
        print("note: not registered - the context is in local east/north metres about the site center")
    return 0


def cmd_check(a) -> int:
    from .check import plot

    print("wrote", plot(Site.load(a.site), out=a.output, extent_m=a.extent))
    return 0


def cmd_earth(a) -> int:
    from .earth import export

    st = export(
        Site.load(a.site),
        a.model,
        out=a.output,
        with_context=a.with_context,
        nudge=not a.no_nudge,
        name=a.name,
    )
    print(
        f"wrote {st['file']} ({st['MB']} MB): {st['lat']:.7f}, {st['lon']:.7f}, heading {st['heading_deg']} deg, "
        f"altitude {st['altitude_m']} m {st['altitude_mode']}"
    )
    print("open it in Google Earth Pro (File > Open) and untick Layers > 3D Buildings")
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

    s = sub.add_parser("fit", help="register the model to the lot parcel from its property lines")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("--hint", type=float, help="approximate bearing of model +Y (deg), to limit the search")
    s.add_argument("--window", type=float, default=30.0, help="search +/- this around --hint (deg)")
    s.set_defaults(func=cmd_fit)

    s = sub.add_parser("register", help="register the model by hand (bearing + one known point)")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("--bearing", type=float, required=True, help="compass bearing of model +Y (deg)")
    s.add_argument("--anchor", required=True, help="x,y of a model point (model.units)")
    s.add_argument("--at", required=True, help="lat,lon of that point")
    s.set_defaults(func=cmd_register)

    s = sub.add_parser("build", help="build the 3D context (context.glb + context.json)")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("-o", "--output", help="output file name in the site folder (default context.glb)")
    s.add_argument(
        "--cut-lot", action="store_true", help="leave the lot parcel empty (your model brings its own site)"
    )
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("check", help="top-down check plot of the context, parcels and model inputs")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("-o", "--output", default="check.png", help="image file in the site folder")
    s.add_argument("--extent", type=float, help="half-width of the plot in metres (default: the radius)")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("earth", help="export the model (and context) as a KMZ for Google Earth Pro")
    s.add_argument("site", nargs="?", default=".")
    s.add_argument("-m", "--model", help="your model as a .glb in the model frame (metres)")
    s.add_argument("-o", "--output", help="output .kmz path (default <site>/site.kmz)")
    s.add_argument("--name", help="document name in Google Earth")
    s.add_argument("--with-context", action="store_true", help="also include context.glb (hidden on open)")
    s.add_argument("--no-nudge", action="store_true", help="place by the parcel fit only, no imagery offset")
    s.set_defaults(func=cmd_earth)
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
