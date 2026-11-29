"""Coordinate frames.

Three frames are used:

* **WGS84** latitude / longitude (degrees).
* **ENU**: local east / north metres about the site center. A local tangent plane is accurate to
  millimetres over the ~1 km a site context covers.
* **Model**: the building model's own plan frame in metres, right-handed, z up. It is tied to ENU by a
  *registration*: the compass bearing of model +Y (``north_bearing_deg``, clockwise from true north)
  and one anchor point known in both frames. With no registration the model frame is ENU itself.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON_EQ = 111320.0


def bearing_vector(deg: float) -> np.ndarray:
    """unit (east, north) vector of a compass bearing"""
    b = math.radians(deg)
    return np.array([math.sin(b), math.cos(b)])


class Frame:
    """WGS84 <-> ENU <-> model conversions for one site."""

    def __init__(self, center: tuple[float, float], registration: dict[str, Any] | None = None):
        self.lat0, self.lon0 = float(center[0]), float(center[1])
        self.kx = M_PER_DEG_LON_EQ * math.cos(math.radians(self.lat0))
        self.registered = bool(registration)
        if registration:
            self.bearing = float(registration["north_bearing_deg"]) % 360.0
            self.anchor_model = np.array(registration["anchor_model_m"], dtype=float)
            self.anchor_enu = np.array(self.ll_to_enu(*registration["anchor_latlon"]))
        else:
            self.bearing = 0.0
            self.anchor_model = np.zeros(2)
            self.anchor_enu = np.zeros(2)
        self.yhat = bearing_vector(self.bearing)  # model +Y in ENU
        self.xhat = bearing_vector(self.bearing + 90.0)  # model +X in ENU (right-handed, z up)

    # WGS84 <-> ENU ------------------------------------------------------------
    def ll_to_enu(self, lat, lon):
        return (np.asarray(lon) - self.lon0) * self.kx, (np.asarray(lat) - self.lat0) * M_PER_DEG_LAT

    def enu_to_ll(self, e, n):
        return self.lat0 + np.asarray(n) / M_PER_DEG_LAT, self.lon0 + np.asarray(e) / self.kx

    # model <-> ENU ------------------------------------------------------------
    def model_to_enu(self, x, y):
        dx = np.asarray(x, dtype=float) - self.anchor_model[0]
        dy = np.asarray(y, dtype=float) - self.anchor_model[1]
        e = self.anchor_enu[0] + dx * self.xhat[0] + dy * self.yhat[0]
        n = self.anchor_enu[1] + dx * self.xhat[1] + dy * self.yhat[1]
        return e, n

    def enu_to_model(self, e, n):
        de = np.asarray(e, dtype=float) - self.anchor_enu[0]
        dn = np.asarray(n, dtype=float) - self.anchor_enu[1]
        x = self.anchor_model[0] + de * self.xhat[0] + dn * self.xhat[1]
        y = self.anchor_model[1] + de * self.yhat[0] + dn * self.yhat[1]
        return x, y

    def model_to_ll(self, x, y):
        return self.enu_to_ll(*self.model_to_enu(x, y))


def registration_from(bearing_deg: float, anchor_model_m, anchor_latlon, **extra) -> dict[str, Any]:
    reg = {
        "north_bearing_deg": round(float(bearing_deg) % 360.0, 4),
        "anchor_model_m": [round(float(v), 4) for v in anchor_model_m],
        "anchor_latlon": [round(float(v), 9) for v in anchor_latlon],
    }
    reg.update(extra)
    return reg
