import json
import math

import numpy as np
import pytest

from sitecontext import fit as FIT
from sitecontext.cli import main
from sitecontext.config import Site
from sitecontext.geo import Frame

pytest.importorskip("scipy")

CENTER = (34.05, -118.52)
# an irregular lot (model metres), so the fit has one answer
LOT_MODEL = [(0.0, 0.0), (20.0, 0.0), (24.0, 40.0), (-3.0, 38.0)]
TRUE_BEARING = 31.0
TRUE_SHIFT = np.array([6.0, -4.0])  # ENU of model (0, 0)


def true_enu(x, y):
    t = math.radians(TRUE_BEARING)
    xh = np.array([math.cos(t), -math.sin(t)])
    yh = np.array([math.sin(t), math.cos(t)])
    return TRUE_SHIFT + x * xh + y * yh


def make_site(tmp_path, units="m", lines=None):
    f0 = Frame(CENTER)
    ring = []
    for x, y in [*LOT_MODEL, LOT_MODEL[0]]:
        lat, lon = f0.enu_to_ll(*true_enu(x, y))
        ring.append([float(lon), float(lat)])
    s = 1 / {"m": 1, "ft": 0.3048}[units]
    if lines is None:
        lines = [[[x * s, y * s] for x, y in [*LOT_MODEL, LOT_MODEL[0]]]]
    site = Site.create(
        tmp_path,
        center=list(CENTER),
        parcels={"source": "la-county", "lot_id": "L1"},
        model={"units": units, "property_lines": lines},
    )
    (site.data / "parcels.json").write_text(
        json.dumps({"features": [{"attributes": {"AIN": "L1"}, "geometry": {"rings": [ring]}}]})
    )
    return site


@pytest.mark.parametrize("units", ["m", "ft"])
def test_fit_recovers_pose(tmp_path, units):
    site = make_site(tmp_path, units)
    reg = FIT.fit(site)
    assert reg["north_bearing_deg"] == pytest.approx(TRUE_BEARING, abs=0.1)
    f = Frame(CENTER, reg)
    for x, y in LOT_MODEL:
        e, n = f.model_to_enu(x, y)
        assert np.hypot(e - true_enu(x, y)[0], n - true_enu(x, y)[1]) < 0.1
    assert FIT.worst_residual(reg) < 0.05


def test_fit_flags_a_bad_line(tmp_path):
    good = [[x, y] for x, y in LOT_MODEL]  # front, east and rear
    bad = [[-0.9, 25.0], [0.1, 15.0]]  # a fence 1.5 m inside the west line, read as the property line
    site = make_site(tmp_path, lines=[good, bad])
    reg = FIT.fit(site)
    meds = [r["median_m"] for r in reg["residuals"]]
    assert meds[0] < 0.3 and meds[1] > 0.5


def test_register_manual(tmp_path):
    Site.create(tmp_path, center=list(CENTER), model={"units": "ft"})
    assert (
        main(["register", str(tmp_path), "--bearing", "12", "--anchor", "10,0", "--at", "34.05,-118.52"]) == 0
    )
    reg = Site.load(tmp_path).cfg["registration"]
    assert reg["anchor_model_m"] == [pytest.approx(3.048), 0.0]
    assert reg["north_bearing_deg"] == 12
