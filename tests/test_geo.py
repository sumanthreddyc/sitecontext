import json

import numpy as np
import pytest

from sitecontext.config import Site, SiteError, unit_scale
from sitecontext.geo import Frame, bearing_vector, registration_from

CENTER = (34.05, -118.5)


def test_bearing_vector():
    np.testing.assert_allclose(bearing_vector(0), [0, 1], atol=1e-12)
    np.testing.assert_allclose(bearing_vector(90), [1, 0], atol=1e-12)


def test_unregistered_frame_is_enu():
    f = Frame(CENTER)
    assert f.model_to_enu(12.0, -3.0) == pytest.approx((12.0, -3.0))


def test_round_trips():
    lat, lon = 34.0512, -118.4987
    reg = registration_from(23.5, [10.0, 4.0], [lat, lon])
    f = Frame(CENTER, reg)
    # the anchor lands on its lat / lon
    la, lo = f.model_to_ll(10.0, 4.0)
    assert (float(la), float(lo)) == pytest.approx((lat, lon), abs=1e-9)
    # model -> ENU -> model
    x, y = f.enu_to_model(*f.model_to_enu(-31.2, 77.0))
    assert (float(x), float(y)) == pytest.approx((-31.2, 77.0))
    # lat / lon -> ENU -> lat / lon
    e, n = f.ll_to_enu(34.049, -118.501)
    assert tuple(map(float, f.enu_to_ll(e, n))) == pytest.approx((34.049, -118.501))


def test_registration_rotation():
    f = Frame(CENTER, registration_from(90.0, [0, 0], CENTER))
    # model +Y points east, model +X points south
    assert tuple(map(float, f.model_to_enu(0, 1))) == pytest.approx((1, 0), abs=1e-12)
    assert tuple(map(float, f.model_to_enu(1, 0))) == pytest.approx((0, -1), abs=1e-12)


def test_vectorised():
    f = Frame(CENTER, registration_from(10, [0, 0], CENTER))
    e, n = f.model_to_enu(np.arange(5.0), np.zeros(5))
    assert e.shape == (5,)
    np.testing.assert_allclose(np.hypot(e, n), np.arange(5.0))


def test_site_units(tmp_path):
    s = Site.create(
        tmp_path, address="1 Main St", model={"units": "ft", "property_lines": [[[0, 0], [100, 0]]]}
    )
    s = Site.load(tmp_path)
    assert s.model_lines("property_lines") == [[(0.0, 0.0), (pytest.approx(30.48), 0.0)]]
    assert json.loads((tmp_path / "site.json").read_text())["address"] == "1 Main St"
    with pytest.raises(SiteError):
        Site.create(tmp_path, address="again")
    with pytest.raises(SiteError):
        unit_scale("furlong")


def test_missing_site(tmp_path):
    with pytest.raises(SiteError):
        Site.load(tmp_path / "nope")
