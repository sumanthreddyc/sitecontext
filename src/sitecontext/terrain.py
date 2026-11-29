"""Terrain sampling from the downloaded DEM (``data/dem.tif`` + its bbox in ``data/meta.json``)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .config import SiteError
from .geo import Frame

NODATA = -9999.0


class DEM:
    """Bilinear sampler over a north-up lat / lon grid of elevations (metres).

    Call it with ENU coordinates (scalars or arrays). Outside the grid the edge value is used.
    """

    def __init__(self, grid: np.ndarray, bbox: list[float], frame: Frame):
        a = np.asarray(grid, dtype=np.float64)
        bad = ~np.isfinite(a) | (a <= NODATA + 1)
        if bad.all():
            raise SiteError("the DEM has no valid cells (is the site outside the terrain source's coverage?)")
        if bad.any():
            a = a.copy()
            a[bad] = np.median(a[~bad])
        self.a = a
        self.H, self.W = a.shape
        self.bbox = [float(v) for v in bbox]  # lon0, lat0, lon1, lat1
        self.frame = frame

    @classmethod
    def load(cls, data_dir: Path, frame: Frame) -> DEM:
        tif = Path(data_dir) / "dem.tif"
        meta_p = Path(data_dir) / "meta.json"
        if not tif.exists() or not meta_p.exists():
            raise SiteError(f"{tif} not found - run `sitecontext fetch` first")
        try:
            from PIL import Image
        except ImportError:
            raise SiteError("reading the DEM needs Pillow: pip install 'sitecontext[terrain]'") from None
        meta = json.loads(meta_p.read_text())
        return cls(np.array(Image.open(tif), dtype=np.float64), meta["dem_bbox"], frame)

    @classmethod
    def flat(cls, elevation: float, frame: Frame) -> DEM:
        la, lo = frame.lat0, frame.lon0
        return cls(np.full((2, 2), float(elevation)), [lo - 1, la - 1, lo + 1, la + 1], frame)

    def __call__(self, e, n):
        lat, lon = self.frame.enu_to_ll(e, n)
        lon0, lat0, lon1, lat1 = self.bbox
        c = (np.asarray(lon) - lon0) / (lon1 - lon0) * self.W - 0.5
        r = (lat1 - np.asarray(lat)) / (lat1 - lat0) * self.H - 0.5
        c = np.clip(c, 0, self.W - 1.000001)
        r = np.clip(r, 0, self.H - 1.000001)
        c0 = np.floor(c).astype(int)
        r0 = np.floor(r).astype(int)
        fc, fr = c - c0, r - r0
        a = self.a
        top = a[r0, c0] * (1 - fc) + a[r0, c0 + 1] * fc
        bot = a[r0 + 1, c0] * (1 - fc) + a[r0 + 1, c0 + 1] * fc
        z = top * (1 - fr) + bot * fr
        return float(z) if np.ndim(z) == 0 else z
