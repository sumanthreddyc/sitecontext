import json

import numpy as np
import pytest

from sitecontext.config import Site
from sitecontext.geo import Frame

CENTER = (34.05, -118.52)


def _osm(frame, ways):
    """OSM XML from {tags, pts (ENU)} dicts"""
    nodes, out, nid = [], [], 1
    for k, w in enumerate(ways):
        refs = []
        for e, n in w["pts"]:
            lat, lon = frame.enu_to_ll(e, n)
            nodes.append(f'<node id="{nid}" lat="{float(lat):.9f}" lon="{float(lon):.9f}"/>')
            refs.append(nid)
            nid += 1
        if w.get("closed"):
            refs.append(refs[0])
        tags = "".join(f'<tag k="{a}" v="{b}"/>' for a, b in w["tags"].items())
        out.append(f'<way id="{100 + k}">' + "".join(f'<nd ref="{r}"/>' for r in refs) + tags + "</way>")
    return '<?xml version="1.0"?><osm version="0.6">' + "".join(nodes) + "".join(out) + "</osm>"


def _square(e, n, d):
    return [(e - d, n - d), (e + d, n - d), (e + d, n + d), (e - d, n + d)]


@pytest.fixture
def demo_site(tmp_path):
    """a synthetic site: one street, a footway, a neighbour, a destroyed house, a house on the lot; flat"""
    f = Frame(CENTER)
    ways = [
        {"tags": {"highway": "residential", "name": "Test St"}, "pts": [(-150, -20), (150, -20)]},
        {"tags": {"highway": "footway"}, "pts": [(-40, -30), (40, -30)]},
        {"tags": {"building": "house", "height": "7.5"}, "pts": _square(40, 10, 6), "closed": True},
        {
            "tags": {"destroyed:building": "house", "damage:event": "fire"},
            "pts": _square(-40, 10, 6),
            "closed": True,
        },
        {"tags": {"building": "house"}, "pts": _square(0, 10, 5), "closed": True},  # on the lot
    ]
    site = Site.create(
        tmp_path,
        center=list(CENTER),
        radius_m=100,
        terrain="flat",
        parcels={"source": "la-county", "lot_id": "LOT"},
    )
    (site.data / "osm.xml").write_text(_osm(f, ways))
    feats = []
    for pid, (e, n) in {"LOT": (0, 10), "NB": (40, 10), "BURN": (-40, 10)}.items():
        ring = []
        for x, y in [*_square(e, n, 12), _square(e, n, 12)[0]]:
            lat, lon = f.enu_to_ll(x, y)
            ring.append([float(lon), float(lat)])
        feats.append(
            {
                "attributes": {"AIN": pid, "SitusHouseNo": "1", "SitusStreet": f"{pid} St"},
                "geometry": {"rings": [ring]},
            }
        )
    (site.data / "parcels.json").write_text(json.dumps({"features": feats}))
    return site


@pytest.fixture
def sloped_dem():
    """replace a site's flat terrain with a DEM rising 'slope' m per m to the east"""

    def make(site, slope=0.1):
        Image = pytest.importorskip("PIL.Image")
        from sitecontext.fetch import bbox_for

        bb = bbox_for(site.center, site.radius_m)
        f = Frame(site.center)
        w = h = 64
        lon = np.linspace(bb[0], bb[2], w)
        east = (lon - lon[0]) * f.kx
        grid = np.tile(east * slope, (h, 1)).astype(np.float32) + 100
        Image.fromarray(grid, mode="F").save(site.data / "dem.tif")
        (site.data / "meta.json").write_text(json.dumps({"dem_bbox": bb}))
        site.cfg.pop("terrain", None)
        site.cfg["datum"] = {"z0_elevation_m": 100.0}
        site.save()

    return make
