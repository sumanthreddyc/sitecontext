"""Download the public data for a site into ``<site>/data``.

Sources (all open, no API keys):

* **Nominatim** (OpenStreetMap) - geocodes the address once, if ``center`` is not given.
* **Overpass API** - OSM buildings, destroyed buildings, roads and paths, land cover. Falls back to one
  bbox call on the main OSM API when the public Overpass servers are busy.
* **USGS 3DEP** - 1/3 arc-second (~10 m, resampled to ~2 m) bare-earth elevations, NAVD88 metres.
  United States only; set ``"terrain": "flat"`` in site.json elsewhere.
* **NOAA NGS GEOID18** and **GeographicLib EGM96** - geoid heights, so that NAVD88 elevations can be
  turned into the EGM96 altitudes Google Earth uses.

Existing files are kept unless ``refresh`` is set.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.parse

from .config import Site, SiteError
from .geo import M_PER_DEG_LAT, M_PER_DEG_LON_EQ, Frame
from .http import get

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
OSM_API_MAP = "https://api.openstreetmap.org/api/0.6/map"
USGS_DEM = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
NGS_GEOID = "https://geodesy.noaa.gov/api/geoid/ght"
GEOID_EVAL = "https://geographiclib.sourceforge.io/cgi-bin/GeoidEval"

MARGIN_M = 60.0  # fetch a little beyond the radius so edge roads and buildings are complete
DEM_CELL_M = 2.0


def log(*a) -> None:
    print("[fetch]", *a, flush=True)


def geocode(address: str) -> tuple[float, float, str]:
    q = urllib.parse.urlencode({"q": address, "format": "json", "limit": 1})
    r = json.loads(get(f"{NOMINATIM}?{q}", min_interval=1.0))
    if not r:
        raise SiteError(
            f"address not found by Nominatim: {address!r} - set site.json 'center' [lat, lon] by hand"
        )
    return float(r[0]["lat"]), float(r[0]["lon"]), r[0].get("display_name", "")


def bbox_for(center: tuple[float, float], radius_m: float) -> list[float]:
    """[lon0, lat0, lon1, lat1] covering radius + margin"""
    lat, lon = center
    r = radius_m + MARGIN_M
    dla = r / M_PER_DEG_LAT
    dlo = r / (M_PER_DEG_LON_EQ * math.cos(math.radians(lat)))
    return [lon - dlo, lat - dla, lon + dlo, lat + dla]


def overpass_query(bb: list[float]) -> str:
    b = f"({bb[1]:.6f},{bb[0]:.6f},{bb[3]:.6f},{bb[2]:.6f})"
    parts = [
        f'way["building"]{b};',
        f'way["destroyed:building"]{b};',
        f'way["highway"]{b};',
        f'way["natural"]{b};',
        f'way["landuse"]{b};',
        f'node["natural"="tree"]{b};',
    ]
    return f"[out:xml][timeout:90];({''.join(parts)});(._;>;);out body;"


def fetch_osm(bb: list[float]) -> tuple[bytes, str]:
    data = urllib.parse.urlencode({"data": overpass_query(bb)}).encode()
    for url in OVERPASS:
        try:
            body = get(url, data=data, timeout=180, retries=1)
            if body.lstrip().startswith(b"<?xml") and b"<osm" in body[:400]:
                return body, url
            log("overpass returned no OSM document from", url)
        except Exception as ex:  # noqa: BLE001 - any failure falls through to the next server
            log("overpass failed", url, ex)
    q = f"bbox={bb[0]:.5f},{bb[1]:.5f},{bb[2]:.5f},{bb[3]:.5f}"
    return get(f"{OSM_API_MAP}?{q}", timeout=180), "api.openstreetmap.org map call"


def fetch_dem(bb: list[float]) -> tuple[bytes, list[int]]:
    lat = (bb[1] + bb[3]) / 2
    w = max(int((bb[2] - bb[0]) * M_PER_DEG_LON_EQ * math.cos(math.radians(lat)) / DEM_CELL_M), 2)
    h = max(int((bb[3] - bb[1]) * M_PER_DEG_LAT / DEM_CELL_M), 2)
    q = urllib.parse.urlencode(
        {
            "bbox": ",".join(f"{v:.6f}" for v in bb),
            "bboxSR": 4326,
            "imageSR": 4326,
            "size": f"{w},{h}",
            "format": "tiff",
            "pixelType": "F32",
            "interpolation": "RSP_BilinearInterpolation",
            "noData": -9999,
            "f": "image",
        }
    )
    body = get(f"{USGS_DEM}?{q}", timeout=240)
    if body[:4] not in (b"II*\x00", b"MM\x00*"):
        raise SiteError(
            "USGS 3DEP did not return a GeoTIFF (site outside the US?) - set site.json terrain to 'flat'"
        )
    return body, [w, h]


def fetch_geoid(lat: float, lon: float) -> dict:
    """GEOID18 (NAVD88 -> ellipsoid) and EGM96 (ellipsoid -> Google Earth altitude) heights, metres"""
    out: dict = {"at": [round(lat, 6), round(lon, 6)]}
    try:
        out["geoid18_m"] = float(json.loads(get(f"{NGS_GEOID}?lat={lat:.5f}&lon={lon:.5f}"))["geoidHeight"])
    except Exception as ex:  # noqa: BLE001
        log("GEOID18 lookup failed:", ex)
    try:
        page = get(f"{GEOID_EVAL}?input={lat:.5f}+{lon:.5f}").decode("utf-8", "replace")
        m = re.search(r"EGM96</a>\s*=\s*<font[^>]*>\s*(-?[\d.]+)", page)
        if m:
            out["egm96_m"] = float(m.group(1))
    except Exception as ex:  # noqa: BLE001
        log("EGM96 lookup failed:", ex)
    if "geoid18_m" not in out or "egm96_m" not in out:
        log(
            "geoid heights incomplete - Google Earth altitudes may be off by up to ~1 m (set site.json geoid by hand)"
        )
    return out


def fetch(site: Site, refresh: bool = False) -> dict:
    """Download everything the later steps need; returns meta.json."""
    cfg = site.cfg
    data = site.data
    meta_p = data / "meta.json"
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}

    if not cfg.get("center"):
        if not cfg.get("address"):
            raise SiteError("site.json needs an 'address' or a 'center' [lat, lon]")
        lat, lon, name = geocode(cfg["address"])
        cfg["center"] = [round(lat, 7), round(lon, 7)]
        log("geocoded", cfg["center"], name)
        site.save()
    center = site.center
    bb = bbox_for(center, site.radius_m)
    meta.update(
        {"center": list(center), "radius_m": site.radius_m, "bbox": bb, "fetched": time.strftime("%Y-%m-%d")}
    )

    from . import parcels

    if refresh or not (data / "osm.xml").exists():
        body, src = fetch_osm(bb)
        (data / "osm.xml").write_bytes(body)
        meta["osm_source"] = src
        log(f"osm {len(body) / 1e6:.1f} MB from {src}")

    if cfg.get("parcels"):
        parcels.fetch_parcels(site, bb, meta, refresh=refresh)
        if not site.lot_parcel_id:
            hit = parcels.parcel_at(parcels.load(site, Frame(center)))
            if hit:
                log(f"the address falls in parcel {hit.id} ({hit.address or 'no situs address'}) -")
                log("  check it is the site, then set parcels.lot_id in site.json")

    flat = cfg.get("terrain") == "flat"
    if not flat and (refresh or not (data / "dem.tif").exists()):
        body, size = fetch_dem(bb)
        (data / "dem.tif").write_bytes(body)
        meta.update({"dem_bbox": bb, "dem_size": size, "dem_source": "USGS 3DEP 1/3 arc-second, NAVD88 m"})
        log("dem", f"{size[0]} x {size[1]}")

    if not flat and (refresh or not cfg.get("geoid")):
        cfg["geoid"] = fetch_geoid(*center)
        log("geoid", cfg["geoid"])

    meta_p.write_text(json.dumps(meta, indent=1))

    # default datum: model z = 0 at the existing ground at the site center
    if not flat and "z0_elevation" not in site.model and (refresh or not cfg.get("datum")):
        from .terrain import DEM

        z = DEM.load(data, Frame(center))(0.0, 0.0)
        cfg["datum"] = {"z0_elevation_m": round(z, 3), "source": "DEM at site center"}
        log(
            f"datum: model z = 0 at elevation {z:.2f} m (ground at the center); set model.z0_elevation to change"
        )
    site.save()
    return meta
