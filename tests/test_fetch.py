import json

import numpy as np
import pytest

from sitecontext import fetch as F
from sitecontext.cli import main
from sitecontext.config import Site
from sitecontext.geo import Frame
from sitecontext.terrain import DEM


def test_bbox_covers_radius():
    bb = F.bbox_for((34.0, -118.0), 300)
    f = Frame((34.0, -118.0))
    e0, n0 = f.ll_to_enu(bb[1], bb[0])
    e1, n1 = f.ll_to_enu(bb[3], bb[2])
    assert e1 == pytest.approx(360, rel=1e-6) and n1 == pytest.approx(360, rel=1e-6)
    assert e0 == pytest.approx(-360, rel=1e-6) and n0 == pytest.approx(-360, rel=1e-6)


def test_overpass_query_has_bbox():
    q = F.overpass_query([-118.1, 34.0, -118.0, 34.1])
    assert "(34.000000,-118.100000,34.100000,-118.000000)" in q
    assert 'way["destroyed:building"]' in q


def test_geocode(monkeypatch):
    monkeypatch.setattr(
        F,
        "get",
        lambda url, **k: json.dumps([{"lat": "34.1", "lon": "-118.2", "display_name": "X"}]).encode(),
    )
    assert F.geocode("1 Main St") == (34.1, -118.2, "X")


def test_dem_sampler_bilinear():
    f = Frame((34.0, -118.0))
    # 2 x 2 grid: west column 0 m, east column 10 m
    dem = DEM(np.array([[0.0, 10.0], [0.0, 10.0]]), [-118.001, 33.999, -117.999, 34.001], f)
    assert dem(0.0, 0.0) == pytest.approx(5.0)
    z = dem(np.array([-1e4, 1e4]), np.array([0.0, 0.0]))
    np.testing.assert_allclose(z, [0.0, 10.0], atol=1e-4)


def test_dem_nodata_filled():
    f = Frame((34.0, -118.0))
    dem = DEM(np.array([[-9999.0, 4.0], [4.0, 4.0]]), [-118.001, 33.999, -117.999, 34.001], f)
    assert dem(0.0, 0.0) == pytest.approx(4.0)


def test_dem_load_from_tif(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    Image.fromarray(np.full((4, 4), 12.5, dtype=np.float32), mode="F").save(tmp_path / "dem.tif")
    (tmp_path / "meta.json").write_text(json.dumps({"dem_bbox": [-118.001, 33.999, -117.999, 34.001]}))
    assert DEM.load(tmp_path, Frame((34.0, -118.0)))(3.0, -2.0) == pytest.approx(12.5)


def test_cli_init(tmp_path, capsys):
    assert main(["init", str(tmp_path / "s"), "--address", "1 Main St", "--radius", "250"]) == 0
    s = Site.load(tmp_path / "s")
    assert s.radius_m == 250 and s.cfg["address"] == "1 Main St"
    assert main(["init", str(tmp_path / "s"), "--address", "again"]) == 2
