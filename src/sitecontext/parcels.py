"""Parcels (property boundaries) from any ArcGIS REST feature layer.

Most US counties publish their parcel map as an ArcGIS feature / map service. Configure it in
``site.json``::

    "parcels": {"source": "la-county", "lot_id": "1234567890"}

or, for any other county::

    "parcels": {"url": "https://.../MapServer/0/query", "id_field": "APN",
                "address_fields": ["SITUS_ADDR"], "lot_id": "..."}

``lot_id`` is the parcel of the site itself. It is optional for the context, but needed to fit the
model to the lot (``sitecontext fit``) and to leave the existing house on the lot out of the context.
"""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from .config import Site, SiteError
from .geo import Frame
from .http import get

PRESETS = {
    "la-county": {
        "url": "https://public.gis.lacounty.gov/public/rest/services/LACounty_Cache/LACounty_Parcel/MapServer/0/query",
        "id_field": "AIN",
        "address_fields": ["SitusHouseNo", "SitusStreet"],
        "note": "Los Angeles County Assessor parcels (AIN)",
    },
}

MAX_PAGES = 20


@dataclass
class Parcel:
    id: str
    address: str
    polygon: Polygon  # ENU metres


def source(cfg: dict) -> dict:
    p = dict(cfg.get("parcels") or {})
    if p.get("source"):
        if p["source"] not in PRESETS:
            raise SiteError(
                f"unknown parcel source {p['source']!r}; presets: {', '.join(PRESETS)} (or give 'url')"
            )
        p = {**PRESETS[p["source"]], **{k: v for k, v in p.items() if k != "source"}}
    if not p.get("url"):
        raise SiteError("site.json parcels needs 'source' (a preset) or 'url' (an ArcGIS layer /query URL)")
    p.setdefault("id_field", "OBJECTID")
    p.setdefault("address_fields", [])
    return p


def query_params(bb: list[float], src: dict, offset: int = 0) -> dict:
    return {
        "geometry": f"{bb[0]},{bb[1]},{bb[2]},{bb[3]}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": ",".join([src["id_field"], *src["address_fields"]]),
        "returnGeometry": "true",
        "outSR": 4326,
        "resultOffset": offset,
        "f": "json",
    }


def fetch_parcels(site: Site, bb: list[float], meta: dict, refresh: bool = False) -> None:
    out = site.data / "parcels.json"
    src = source(site.cfg)
    meta["parcel_source"] = {k: src[k] for k in ("url", "id_field", "address_fields")}
    if out.exists() and not refresh:
        return
    features: list = []
    for page in range(MAX_PAGES):
        q = urllib.parse.urlencode(query_params(bb, src, offset=len(features)))
        d = json.loads(get(f"{src['url']}?{q}"))
        if "error" in d:
            raise SiteError(f"parcel service error: {d['error']}")
        features += d.get("features", [])
        if not d.get("exceededTransferLimit"):
            break
        if page == MAX_PAGES - 1:
            print("[fetch] parcel paging limit reached - reduce radius_m", flush=True)
    out.write_text(json.dumps({"features": features}))
    print(f"[fetch] parcels {len(features)}", flush=True)


def load(site: Site, frame: Frame) -> list[Parcel]:
    p = site.data / "parcels.json"
    if not p.exists() or not site.cfg.get("parcels"):
        return []
    src = source(site.cfg)
    result = []
    for f in json.loads(p.read_text()).get("features", []):
        a = f.get("attributes") or {}
        addr = " ".join(str(a.get(k) or "").strip() for k in src["address_fields"]).strip()
        addr = " ".join(w for w in addr.split() if w != "0").title()  # public parcels carry house number 0
        rings = (f.get("geometry") or {}).get("rings") or []
        if not rings:
            continue
        # ArcGIS rings: outer rings clockwise, holes counter-clockwise; a union of all rings is close enough
        polys = []
        for ring in rings:
            if len(ring) < 4:
                continue
            e, n = frame.ll_to_enu([q[1] for q in ring], [q[0] for q in ring])
            polys.append(Polygon(list(zip(e, n))).buffer(0))
        if polys:
            result.append(Parcel(str(a.get(src["id_field"])), addr, unary_union(polys)))
    return result


def lot_polygon(site: Site, parcels: list[Parcel]) -> Polygon | None:
    lid = site.lot_parcel_id
    if not lid:
        return None
    shapes = [p.polygon for p in parcels if p.id == lid]
    if not shapes:
        raise SiteError(f"lot parcel {lid} is not in data/parcels.json (check parcels.lot_id)")
    return unary_union(shapes)


def parcel_at(parcels: list[Parcel], e: float = 0.0, n: float = 0.0, within_m: float = 15.0) -> Parcel | None:
    """the parcel containing (e, n), else the nearest within ``within_m`` (geocoded points often fall in the street)"""
    pt = Point(e, n)
    hits = [p for p in parcels if p.polygon.contains(pt)]
    if hits:
        return min(hits, key=lambda p: p.polygon.area)
    near = [p for p in parcels if p.polygon.distance(pt) <= within_m]
    return min(near, key=lambda p: p.polygon.distance(pt)) if near else None
