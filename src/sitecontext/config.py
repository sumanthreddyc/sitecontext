"""The site folder and its ``site.json``.

A site folder holds everything for one site::

    site.json        the inputs (address, radius, parcel source, model inputs) and the derived values
                     (center, registration, datum, geoid) that later steps write back
    data/            downloaded public data (osm.xml, parcels.json, dem.tif, meta.json)
    context.glb      the built context (``sitecontext build``)

Model inputs (``model`` block) are given in the model's own plan coordinates, in ``model.units``
(``m``, ``ft`` or ``in``). Internally everything is metres.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

UNITS = {"m": 1.0, "ft": 0.3048, "in": 0.0254, "mm": 0.001, "cm": 0.01}

CONFIG_NAME = "site.json"
DATA_DIR = "data"


class SiteError(Exception):
    """A user-facing problem with the site inputs or data (printed without a traceback)."""


def unit_scale(units: str) -> float:
    try:
        return UNITS[units]
    except KeyError:
        raise SiteError(f"unknown units {units!r}; use one of {', '.join(UNITS)}") from None


@dataclass
class Site:
    """A site folder. ``cfg`` is the parsed ``site.json``; call :meth:`save` after changing it."""

    root: Path
    cfg: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ files
    @classmethod
    def load(cls, root: str | Path) -> Site:
        root = Path(root)
        p = root / CONFIG_NAME
        if not p.exists():
            raise SiteError(f"{p} not found - create it with `sitecontext init {root} --address ...`")
        return cls(root, json.loads(p.read_text(encoding="utf-8")))

    @classmethod
    def create(cls, root: str | Path, **cfg: Any) -> Site:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        if (root / CONFIG_NAME).exists():
            raise SiteError(f"{root / CONFIG_NAME} already exists")
        site = cls(root, {k: v for k, v in cfg.items() if v is not None})
        site.save()
        return site

    def save(self) -> None:
        (self.root / CONFIG_NAME).write_text(json.dumps(self.cfg, indent=2) + "\n", encoding="utf-8")

    @property
    def data(self) -> Path:
        d = self.root / DATA_DIR
        d.mkdir(exist_ok=True)
        return d

    def path(self, name: str) -> Path:
        return self.root / name

    # ------------------------------------------------------------------ values
    @property
    def center(self) -> tuple[float, float]:
        c = self.cfg.get("center")
        if not c:
            raise SiteError("site.json has no center - run `sitecontext fetch` (it geocodes the address)")
        return float(c[0]), float(c[1])

    @property
    def radius_m(self) -> float:
        return float(self.cfg.get("radius_m", 300))

    @property
    def model(self) -> dict[str, Any]:
        return self.cfg.get("model") or {}

    @property
    def scale(self) -> float:
        """metres per model unit"""
        return unit_scale(self.model.get("units", "m"))

    def model_lines(self, key: str) -> list[list[tuple[float, float]]]:
        """polylines from the model block (``property_lines``, ``cutout``), converted to metres"""
        s = self.scale
        out = []
        for line in self.model.get(key) or []:
            pts = [(float(p[0]) * s, float(p[1]) * s) for p in line]
            if len(pts) >= 2:
                out.append(pts)
        return out

    @property
    def lot_parcel_id(self) -> str | None:
        v = (self.cfg.get("parcels") or {}).get("lot_id")
        return None if v in (None, "") else str(v)

    @property
    def z0_elevation_m(self) -> float:
        """elevation (m, vertical datum of the terrain source) of model z = 0"""
        m = self.model
        if m.get("z0_elevation") is not None:
            return float(m["z0_elevation"]) * self.scale
        d = self.cfg.get("datum") or {}
        return float(d.get("z0_elevation_m", 0.0))
