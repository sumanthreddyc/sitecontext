"""Top-down check plot (model frame): the context, every parcel, the lot, and the model's own inputs.

Look at it before using a registration: the red dashed property lines must sit on the green lot, the
model street on the OSM road, and no neighbouring building inside the site.
"""

from __future__ import annotations

import numpy as np

from . import parcels as P
from .config import Site, SiteError
from .geo import Frame
from .gltf import read_glb

COLOURS = {
    "terrain": "#e9e4d8",
    "scrub": "#cfd8b8",
    "asphalt": "#555555",
    "paving": "#a5a5a5",
    "dirt": "#b9976b",
    "building": "#8f8f8f",
    "destroyed": "#d9a05b",
}
ORDER = ["terrain", "scrub", "dirt", "paving", "asphalt", "destroyed", "building"]


def plot(site: Site, out: str = "check.png", extent_m: float | None = None, title: str | None = None) -> str:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.collections import PolyCollection
    except ImportError:
        raise SiteError("check needs matplotlib: pip install 'sitecontext[plot]'") from None
    glb = site.path("context.glb")
    if not glb.exists():
        raise SiteError("context.glb not found - run `sitecontext build` first")
    f = Frame(site.center, site.cfg.get("registration"))
    meshes = read_glb(glb)
    fig, ax = plt.subplots(figsize=(10, 10), dpi=110)
    for mat in ORDER:
        polys = [m.vertices[m.faces][:, :, :2] for m in meshes if m.material == mat]
        if polys:
            tris = np.concatenate(polys)
            if mat in ("building", "destroyed"):  # roofs only: keep triangles with a real footprint
                u, v = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
                area = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
                tris = tris[area > 1e-6]
            ax.add_collection(
                PolyCollection(
                    tris, facecolors=COLOURS[mat], edgecolors="face", linewidths=0.3, zorder=ORDER.index(mat)
                )
            )
    parcels = P.load(site, f)
    for p in parcels:
        for g in getattr(p.polygon, "geoms", [p.polygon]):
            x, y = f.enu_to_model(*np.array(g.exterior.coords).T)
            ax.plot(x, y, color="#6b6b6b", lw=0.4, zorder=10)
    lot = P.lot_polygon(site, parcels)
    if lot is not None:
        for g in getattr(lot, "geoms", [lot]):
            x, y = f.enu_to_model(*np.array(g.exterior.coords).T)
            ax.plot(x, y, color="#1a9850", lw=2.2, zorder=11, label="lot parcel")
    for k, line in enumerate(site.model_lines("property_lines")):
        a = np.array(line)
        ax.plot(
            a[:, 0],
            a[:, 1],
            "--",
            color="#d7301f",
            lw=1.6,
            zorder=12,
            label="model property lines" if k == 0 else None,
        )
    for k, line in enumerate(site.model_lines("cutout")):
        a = np.array([*line, line[0]])
        ax.plot(
            a[:, 0], a[:, 1], color="#7a0177", lw=1.0, zorder=12, label="model cutout" if k == 0 else None
        )
    r = extent_m or site.radius_m
    cx, cy = (float(v) for v in f.enu_to_model(0.0, 0.0))  # the site center
    ax.set_xlim(cx - r, cx + r)
    ax.set_ylim(cy - r, cy + r)
    ax.set_aspect("equal")
    ax.set_facecolor("#f7f5ef")
    frame = "model frame (m)" if f.registered else "east / north (m) about the site center"
    ax.set_title(title or f"{site.cfg.get('address', 'site')} - {frame}", fontsize=10)
    ax.text(
        0.01, 0.01, "Data: (c) OpenStreetMap contributors (ODbL), USGS 3DEP, county parcels",
        transform=ax.transAxes, fontsize=7, color="#555555",
    )  # fmt: skip
    from matplotlib.patches import Patch

    handles, labels = ax.get_legend_handles_labels()
    for mat, label in (("building", "building (OSM)"), ("destroyed", "destroyed building (OSM)")):
        if any(m.material == mat for m in meshes):
            handles.append(Patch(facecolor=COLOURS[mat]))
            labels.append(label)
    if handles:
        ax.legend(handles, labels, loc="upper right", fontsize=8)
    # north arrow
    nx, ny = f.xhat[1], f.yhat[1]  # true north in model axes
    ax.annotate("N", xy=(0.93 + 0.04 * nx, 0.12 + 0.04 * ny), xytext=(0.93, 0.12), xycoords="axes fraction",
                arrowprops={"arrowstyle": "->", "lw": 1.5}, ha="center", va="center", fontsize=9)  # fmt: skip
    path = site.path(out)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)
