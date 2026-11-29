import json

import pytest

from sitecontext import parcels as P
from sitecontext.config import Site, SiteError
from sitecontext.geo import Frame

CENTER = (34.0, -118.0)


def square(lat, lon, d=0.0002):
    return [
        [lon - d, lat - d],
        [lon - d, lat + d],
        [lon + d, lat + d],
        [lon + d, lat - d],
        [lon - d, lat - d],
    ]


def make_site(tmp_path, lot_id=None):
    site = Site.create(tmp_path, center=list(CENTER), parcels={"source": "la-county", "lot_id": lot_id})
    feats = [
        {
            "attributes": {"AIN": "111", "SitusHouseNo": "10", "SitusStreet": "MAIN  ST"},
            "geometry": {"rings": [square(*CENTER)]},
        },
        {
            "attributes": {"AIN": "222", "SitusHouseNo": "12", "SitusStreet": "MAIN ST"},
            "geometry": {"rings": [square(34.0, -117.9995)]},
        },
    ]
    (site.data / "parcels.json").write_text(json.dumps({"features": feats}))
    return site


def test_presets_and_custom():
    assert P.source({"parcels": {"source": "la-county"}})["id_field"] == "AIN"
    custom = P.source({"parcels": {"url": "https://x/query", "id_field": "APN"}})
    assert custom["address_fields"] == []
    with pytest.raises(SiteError):
        P.source({"parcels": {"source": "atlantis"}})
    with pytest.raises(SiteError):
        P.source({"parcels": {}})


def test_load_and_lot(tmp_path):
    site = make_site(tmp_path, lot_id="111")
    f = Frame(CENTER)
    ps = P.load(site, f)
    assert [p.id for p in ps] == ["111", "222"]
    assert ps[0].address == "10 Main St"
    # 0.0004 deg square ~ 44.5 m x 36.9 m
    assert ps[0].polygon.area == pytest.approx(44.45 * 36.9, rel=0.01)
    assert P.lot_polygon(site, ps).equals(ps[0].polygon)
    assert P.parcel_at(ps).id == "111"


def test_missing_lot(tmp_path):
    site = make_site(tmp_path, lot_id="999")
    with pytest.raises(SiteError):
        P.lot_polygon(site, P.load(site, Frame(CENTER)))


def test_paging(tmp_path, monkeypatch):
    site = make_site(tmp_path)
    (site.data / "parcels.json").unlink()
    pages = [
        {
            "features": [{"attributes": {"AIN": "1"}, "geometry": {"rings": [square(*CENTER)]}}],
            "exceededTransferLimit": True,
        },
        {"features": [{"attributes": {"AIN": "2"}, "geometry": {"rings": [square(*CENTER)]}}]},
    ]
    calls = []
    monkeypatch.setattr(
        P, "get", lambda url, **k: calls.append(url) or json.dumps(pages[len(calls) - 1]).encode()
    )
    P.fetch_parcels(site, [-118.01, 33.99, -117.99, 34.01], {})
    assert len(calls) == 2 and "resultOffset=1" in calls[1]
    assert len(json.loads((site.data / "parcels.json").read_text())["features"]) == 2
