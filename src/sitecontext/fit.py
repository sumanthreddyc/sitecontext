"""Register the model to the world.

``fit`` - automatic: a rigid 2D fit (rotation + translation, no scale) of the model's property lines
(``model.property_lines``, read off the site plan) onto the county parcel of the lot.

* every property-line sample should lie on the parcel boundary;
* coarse search over all bearings (or a hint +/- window) and translations on a precomputed distance
  field, then Nelder-Mead from the best seeds;
* a Huber loss, so one misread line does not drag the whole fit.

Read the residuals it reports: a line whose median distance is more than ~0.3 m is a misread line (a
fence set inside the boundary, a setback line) or the wrong parcel. Fix the input; do not accept it.
Sheet north arrows are often several degrees off true north, which is why the fit uses the parcel.

``register`` - manual: give the bearing of model +Y and one point known in both frames.
"""

from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import LineString

from . import parcels as P
from .config import Site, SiteError
from .geo import Frame, registration_from

GRID_M = 0.25
SAMPLE_M = 0.3
HUBER_M = 0.5
WARN_RESIDUAL_M = 0.3


def _axes(theta_deg: float) -> tuple[np.ndarray, np.ndarray]:
    t = math.radians(theta_deg)
    return np.array([math.cos(t), -math.sin(t)]), np.array([math.sin(t), math.cos(t)])  # model +X, +Y in ENU


def _huber(d: np.ndarray, k: float = HUBER_M) -> np.ndarray:
    return np.where(d < k, 0.5 * d * d, k * (d - 0.5 * k))


def _distance_field(boundary, bounds, pad: float = 40.0):
    try:
        from scipy.ndimage import distance_transform_edt
    except ImportError:
        raise SiteError("fit needs scipy: pip install 'sitecontext[fit]'") from None

    x0, y0, x1, y1 = bounds
    gx = np.arange(x0 - pad, x1 + pad, GRID_M)
    gy = np.arange(y0 - pad, y1 + pad, GRID_M)
    mask = np.ones((len(gy), len(gx)), bool)
    for s in np.arange(0, boundary.length, GRID_M / 2):
        q = boundary.interpolate(s)
        i, j = int((q.y - gy[0]) / GRID_M), int((q.x - gx[0]) / GRID_M)
        if 0 <= i < len(gy) and 0 <= j < len(gx):
            mask[i, j] = False
    return gx, gy, distance_transform_edt(mask) * GRID_M


def _icp(Pc: np.ndarray, boundary, theta: float, t: np.ndarray, iters: int = 200):
    """robust point-to-boundary ICP; returns (huber cost, bearing, translation)"""
    for _ in range(iters):
        xh, yh = _axes(theta)
        W = Pc[:, :1] * xh + Pc[:, 1:] * yh + t
        near = shapely.get_coordinates(shapely.shortest_line(shapely.points(W), boundary)).reshape(-1, 2, 2)[
            :, 1
        ]
        d = np.hypot(*(W - near).T)
        w = np.where(d < HUBER_M, 1.0, HUBER_M / np.maximum(d, 1e-12))
        # weighted 2D Procrustes: R @ Pc + t ~ near, R = [xh yh] (columns)
        pm = (w[:, None] * Pc).sum(0) / w.sum()
        qm = (w[:, None] * near).sum(0) / w.sum()
        H = ((Pc - pm) * w[:, None]).T @ (near - qm)
        U, _, Vt = np.linalg.svd(H)
        Rm = Vt.T @ U.T
        if np.linalg.det(Rm) < 0:
            Vt[-1] *= -1
            Rm = Vt.T @ U.T
        new_theta = math.degrees(math.atan2(-Rm[1, 0], Rm[0, 0]))
        new_t = qm - Rm @ pm
        done = abs(((new_theta - theta + 180) % 360) - 180) < 1e-6 and np.hypot(*(new_t - t)) < 1e-6
        theta, t = new_theta, new_t
        if done:
            break
    xh, yh = _axes(theta)
    W = Pc[:, :1] * xh + Pc[:, 1:] * yh + t
    d = shapely.distance(shapely.points(W), boundary)
    return float(_huber(d).mean()), float(theta), t


def fit_lines_to_polygon(lines_m, lot, hint: float | None = None, window: float = 30.0) -> dict:
    """Fit model polylines (metres) onto the boundary of ``lot`` (shapely polygon, ENU metres).

    Returns bearing of model +Y, the model point used as anchor, its ENU position and residuals.
    """
    pts = []
    for line in lines_m:
        ls = LineString(line)
        pts += [ls.interpolate(s).coords[0] for s in np.arange(0, ls.length + 1e-9, SAMPLE_M)]
    if len(pts) < 10:
        raise SiteError("model.property_lines is empty or too short to fit")
    Pm = np.array(pts)
    c0 = Pm.mean(axis=0)
    Pc = Pm - c0
    bd = lot.boundary
    gx, gy, D = _distance_field(bd, lot.bounds)

    def lookup(W):
        i = np.clip(((W[..., 1] - gy[0]) / GRID_M).astype(int), 0, len(gy) - 1)
        j = np.clip(((W[..., 0] - gx[0]) / GRID_M).astype(int), 0, len(gx) - 1)
        return D[i, j]

    # 1. coarse search on the distance field, with a thinned sample
    Ps = Pc[:: max(1, len(Pc) // 120)]
    thetas = (
        np.arange(hint - window, hint + window + 0.01, 1.0) if hint is not None else np.arange(0, 360, 2.0)
    )
    x0, y0, x1, y1 = lot.bounds
    tx = np.arange(x0, x1 + 0.01, 1.0)
    ty = np.arange(y0, y1 + 0.01, 1.0)
    seeds = []
    for th in thetas:  # all translations of one bearing in one lookup
        xh, yh = _axes(th)
        R = Ps[:, :1] * xh + Ps[:, 1:] * yh
        W = np.empty((len(R), len(tx), len(ty), 2))
        W[..., 0] = R[:, None, None, 0] + tx[None, :, None]
        W[..., 1] = R[:, None, None, 1] + ty[None, None, :]
        c = _huber(lookup(W)).mean(axis=0)
        a, b = np.unravel_index(np.argmin(c), c.shape)
        seeds.append((float(c[a, b]), float(th), float(tx[a]), float(ty[b])))
    seeds.sort()
    picked = []  # distinct bearings only
    for sd in seeds:
        if all(abs(((sd[1] - q[1] + 180) % 360) - 180) > 4 for q in picked):
            picked.append(sd)
        if len(picked) == 6:
            break

    # 2. robust ICP on the exact boundary from each seed
    results = sorted((_icp(Pc, bd, th, np.array([ex, ey])) for _, th, ex, ey in picked), key=lambda r: r[0])
    cost_best, th, (tex, tey) = results[0]
    th = th % 360.0
    xh, yh = _axes(th)
    per_line = []
    for k, line in enumerate(lines_m):
        Q = np.array(line) - c0
        ls = LineString(Q[:, :1] * xh + Q[:, 1:] * yh + [tex, tey])
        d = [bd.distance(ls.interpolate(s)) for s in np.linspace(0, ls.length, 25)]
        per_line.append(
            {"line": k, "median_m": round(float(np.median(d)), 3), "max_m": round(float(np.max(d)), 3)}
        )
    # a different bearing that scores nearly as well means the input is ambiguous
    second = next(
        (
            r[1] % 360
            for r in results[1:]
            if abs(((r[1] - th + 180) % 360) - 180) > 5 and r[0] < 4 * cost_best + 0.01
        ),
        None,
    )
    return {
        "north_bearing_deg": th,
        "anchor_model_m": c0.tolist(),
        "anchor_enu_m": [tex, tey],
        "residuals": per_line,
        "cost": float(cost_best),
        "next_best_bearing_deg": None if second is None else round(second, 2),
    }


def fit(site: Site, hint: float | None = None, window: float = 30.0) -> dict:
    f0 = Frame(site.center)
    lot = P.lot_polygon(site, P.load(site, f0))
    if lot is None:
        raise SiteError("fit needs parcels with parcels.lot_id in site.json (or use `sitecontext register`)")
    lines = site.model_lines("property_lines")
    if not lines:
        raise SiteError("fit needs model.property_lines (polylines in model coordinates, model.units)")
    r = fit_lines_to_polygon(lines, lot, hint=hint, window=window)
    lat, lon = f0.enu_to_ll(*r["anchor_enu_m"])
    reg = registration_from(
        r["north_bearing_deg"],
        r["anchor_model_m"],
        [float(lat), float(lon)],
        method=f"parcel fit to {site.lot_parcel_id}",
        residuals=r["residuals"],
        next_best_bearing_deg=r["next_best_bearing_deg"],
    )
    site.cfg["registration"] = reg
    site.save()
    return reg


def register(site: Site, bearing: float, anchor_model, anchor_latlon) -> dict:
    s = site.scale
    reg = registration_from(
        bearing, [float(v) * s for v in anchor_model], [float(v) for v in anchor_latlon], method="manual"
    )
    site.cfg["registration"] = reg
    site.save()
    return reg


def worst_residual(reg: dict) -> float:
    return max((r["median_m"] for r in reg.get("residuals", [])), default=0.0)
