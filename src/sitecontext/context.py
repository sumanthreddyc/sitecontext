"""Build the 3D context: terrain, roads and paths, neighbouring buildings, destroyed-building pads.

Everything is built in ENU metres and written in the model frame (metres, z up, z = 0 at the datum
elevation), so the context GLB drops straight into the model's coordinate system.

* **terrain** - the DEM on a 2 m grid inside the radius, flattened under roads; optionally cut out
  exactly along the site outline (``model.cutout`` and/or the lot) with a ground skirt down the cut
  edge, so a modelled site never overlaps the context.
* **roads** - OSM highways buffered to a typical width for their class, merged per street, draped on
  a smoothed centreline profile (no DEM noise on the asphalt). Footways, steps and trails drape on the
  ground.
* **buildings** - OSM footprints extruded to ``height`` / ``building:levels`` (US county imports often
  carry real heights), default 6 m, flat-roofed. Each carries its address from the parcel layer.
* **destroyed buildings** - OSM ``destroyed:building=*`` (e.g. after the 2025 Los Angeles fires) as bare
  pads, never as standing houses.

OSM road lines are traced from aerial imagery and can be metres off the county parcels. Give the
model's street centreline (``model.street``) and the OSM roads are shifted onto it; the shift is kept
in ``context.json`` and reused by ``earth`` as the imagery offset.
"""

from __future__ import annotations

import json

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

from . import osm
from . import parcels as P
from .config import Site, SiteError
from .geo import Frame
from .gltf import Mesh, write_glb
from .terrain import DEM

STEP_M = 2.0
SKIRT_M = 8.0
DEFAULT_HEIGHT_M = 6.0
LEVEL_M = 3.2
ROAD_W = {
    "motorway": 14.0, "trunk": 13.0, "primary": 12.0, "secondary": 12.0, "tertiary": 11.0,
    "residential": 9.6, "unclassified": 8.0, "living_street": 6.0, "service": 4.0, "track": 3.0,
    "footway": 1.6, "path": 1.4, "steps": 1.6, "cycleway": 2.0, "pedestrian": 4.0,
    "motorway_link": 8.0, "trunk_link": 8.0, "primary_link": 8.0, "secondary_link": 8.0, "tertiary_link": 8.0,
}  # fmt: skip
ROAD_MAT = {
    "footway": "paving",
    "steps": "paving",
    "pedestrian": "paving",
    "cycleway": "paving",
    "path": "dirt",
    "track": "dirt",
}
FOOT = ("footway", "path", "steps", "track", "cycleway", "pedestrian")
SCRUB = ("scrub", "wood", "heath", "grassland")


def _ccw(q):
    a, b, c = q
    return q if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) >= 0 else [a, c, b]


def _triangles(poly) -> list:
    out = []
    for p in getattr(poly, "geoms", [poly]):
        if p.is_empty or p.area < 1e-4:
            continue
        for tri in shapely.constrained_delaunay_triangles(p).geoms:
            out.append(_ccw(list(tri.exterior.coords)[:3]))
    return out


class Builder:
    def __init__(self, site: Site, cut_lot: bool = False):
        self.site = site
        self.f = Frame(site.center, site.cfg.get("registration"))
        self.z0 = site.z0_elevation_m
        flat = site.cfg.get("terrain") == "flat"
        self.ground = DEM.flat(self.z0, self.f) if flat else DEM.load(site.data, self.f)
        self.R = site.radius_m
        self.limit = Point(0, 0).buffer(self.R, 64)  # around the site center
        self.center = np.zeros(2)
        osm_path = site.data / "osm.xml"
        if not osm_path.exists():
            raise SiteError(f"{osm_path} not found - run `sitecontext fetch` first")
        self.ways, self.trees = osm.load(osm_path, self.f)
        self.parcels = P.load(site, self.f)
        self.lot = P.lot_polygon(site, self.parcels)
        cut = [
            Polygon(list(zip(*self.f.model_to_enu(*np.array(c).T)))).buffer(0)
            for c in site.model_lines("cutout")
            if len(c) >= 3
        ]
        if cut_lot and self.lot is not None:
            cut.append(self.lot)
        self.cut = unary_union(cut).buffer(0.05).simplify(0.05) if cut else Polygon()
        self.meshes: list[Mesh] = []
        self.info: dict = {}

    # -------------------------------------------------------------- helpers
    def to_model(self, pts_enu, z_elev) -> np.ndarray:
        e, n = np.asarray(pts_enu, dtype=float).T
        x, y = self.f.enu_to_model(e, n)
        return np.column_stack([x, y, np.asarray(z_elev, dtype=float) - self.z0])

    def add(self, name, material, tris_enu, zfun, extras):
        if not tris_enu:
            return
        pts = np.array([p for t in tris_enu for p in t])
        V = self.to_model(pts, zfun(pts[:, 0], pts[:, 1]))
        self.meshes.append(Mesh(name, material, V, np.arange(len(V)).reshape(-1, 3), extras))

    # -------------------------------------------------------------- steps
    def street_shift(self) -> np.ndarray:
        st = self.site.model.get("street") or {}
        if not (st.get("osm_name") and st.get("centerline")):
            return np.zeros(2)
        road = unary_union([LineString(w.points) for w in self.ways if w.tags.get("name") == st["osm_name"]])
        if road.is_empty:
            print(f"[build] WARNING: no OSM road named {st['osm_name']!r} - OSM roads not snapped")
            return np.zeros(2)
        s = self.site.scale
        cl = np.array(st["centerline"], dtype=float) * s
        line = LineString(list(zip(*self.f.model_to_enu(cl[:, 0], cl[:, 1]))))
        mid = line.interpolate(0.5, normalized=True)
        _, near = nearest_points(mid, road)
        shift = np.array([mid.x - near.x, mid.y - near.y])
        if np.hypot(*shift) > 15:
            print("[build] WARNING: OSM road shift > 15 m - check model.street.centerline / osm_name")
        return shift

    def roads(self, shift):
        sh = lambda pts: [(x + shift[0], y + shift[1]) for x, y in pts]  # noqa: E731
        self.road_lines = [
            (
                w.tags.get("name") or w.tags["highway"],
                w.tags["highway"],
                LineString(sh(w.points)),
                ROAD_W[w.tags["highway"]],
            )
            for w in self.ways
            if w.tags.get("highway") in ROAD_W and w.tags.get("area") != "yes"
        ]
        self.profiles = []
        for _, hw, ls, wd in self.road_lines:
            if hw in FOOT or ls.length < 1:
                continue
            s = np.linspace(0, ls.length, max(int(ls.length / 2), 1) + 1)
            xy = np.array([ls.interpolate(v).coords[0] for v in s])
            z = np.asarray(self.ground(xy[:, 0], xy[:, 1]))
            k = 7  # ~30 m running mean
            zs = np.convolve(np.pad(z, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
            self.profiles.append((ls, s, zs, wd))
        self.road_area = (
            unary_union([ls.buffer(wd / 2 + 1.5) for ls, _, _, wd in self.profiles])
            if self.profiles
            else Polygon()
        )
        groups: dict = {}
        for name, hw, ls, wd in self.road_lines:
            g = (
                ls.buffer(wd / 2, cap_style="flat" if hw in FOOT else "round")
                .intersection(self.limit)
                .difference(self.cut)
            )
            if not g.is_empty:
                groups.setdefault((name, hw), []).append(g)
        for (name, hw), gs in groups.items():
            mat = ROAD_MAT.get(hw, "asphalt")
            geom = shapely.segmentize(unary_union(gs), 2.0)
            if mat == "asphalt":
                zf = lambda e, n: self.road_z(e, n, 2.0, fallback=True) + 0.08  # noqa: E731
            else:
                zf = lambda e, n: np.asarray(self.ground(e, n)) + 0.12  # noqa: E731
            self.add(
                f"{name}",
                mat,
                _triangles(geom),
                zf,
                {"kind": "road" if mat == "asphalt" else "path", "highway": hw, "source": "OpenStreetMap"},
            )
        self.info["roads"] = len(groups)

    def road_z(self, e, n, maxd, fallback=False):
        e, n = np.atleast_1d(e).astype(float), np.atleast_1d(n).astype(float)
        best_d = np.full(len(e), np.inf)
        z = np.asarray(self.ground(e, n), dtype=float).copy() if fallback else np.full(len(e), np.nan)
        pts = shapely.points(e, n)
        for ls, s, zs, wd in self.profiles:
            d = shapely.distance(pts, ls)
            take = (d <= wd / 2 + maxd) & (d < best_d)
            if take.any():
                z[take] = np.interp(shapely.line_locate_point(ls, pts[take]), s, zs)
                best_d[take] = d[take]
        return z

    def terrain(self):
        xs = np.arange(-self.R, self.R + STEP_M, STEP_M)
        E, N = np.meshgrid(xs + self.center[0], xs + self.center[1], indexing="ij")
        Z = np.asarray(self.ground(E.ravel(), N.ravel())).reshape(E.shape)
        if not self.road_area.is_empty:  # flatten under roads (slightly below the asphalt)
            inside = shapely.contains_xy(self.road_area, E.ravel(), N.ravel())
            if inside.any():
                zr = self.road_z(E.ravel()[inside], N.ravel()[inside], 1.5)
                ok = ~np.isnan(zr)
                flatZ = Z.ravel()
                idx = np.flatnonzero(inside)[ok]
                flatZ[idx] = zr[ok] - 0.15
                Z = flatZ.reshape(E.shape)
        scr = [Polygon(w.points).buffer(0) for w in self.ways if w.tags.get("natural") in SCRUB and w.closed]
        scrub = unary_union(scr) if scr else Polygon()

        def zcell(i, j, e, n):
            u = np.clip((e - E[i, j]) / STEP_M, 0, 1)
            v = np.clip((n - N[i, j]) / STEP_M, 0, 1)
            return (Z[i, j] * (1 - u) + Z[i + 1, j] * u) * (1 - v) + (
                Z[i, j + 1] * (1 - u) + Z[i + 1, j + 1] * u
            ) * v

        ce, cn = E[:-1, :-1] + STEP_M / 2, N[:-1, :-1] + STEP_M / 2
        # cells wholly inside the radius, and the ring of cells the circle crosses (clipped exactly)
        corner_r = np.hypot(E - self.center[0], N - self.center[1])
        rmax = np.maximum.reduce([corner_r[:-1, :-1], corner_r[1:, :-1], corner_r[:-1, 1:], corner_r[1:, 1:]])
        rmin = np.minimum.reduce([corner_r[:-1, :-1], corner_r[1:, :-1], corner_r[:-1, 1:], corner_r[1:, 1:]])
        on_rim = (rmin < self.R) & (rmax > self.R)
        keep = (rmax <= self.R) | on_rim
        is_scrub = shapely.contains_xy(scrub, ce, cn) if not scrub.is_empty else np.zeros_like(keep)
        cut_edge = np.zeros_like(keep)
        in_cut = np.zeros_like(keep)
        if not self.cut.is_empty:
            cells = shapely.box(E[:-1, :-1], N[:-1, :-1], E[1:, 1:], N[1:, 1:])
            cut_edge = shapely.intersects(cells, self.cut.boundary)
            in_cut = shapely.contains_xy(self.cut, ce, cn) & ~cut_edge
        V: dict[str, list] = {"terrain": [], "scrub": []}
        F: dict[str, list] = {"terrain": [], "scrub": []}
        vid: dict[str, dict] = {"terrain": {}, "scrub": {}}

        def vert(m, i, j):
            key = (i, j)
            if key not in vid[m]:
                vid[m][key] = len(V[m])
                V[m].append((E[i, j], N[i, j], Z[i, j]))
            return vid[m][key]

        clipped = 0
        for i, j in zip(*np.nonzero(keep & ~in_cut)):
            m = "scrub" if is_scrub[i, j] else "terrain"
            if cut_edge[i, j] or on_rim[i, j]:
                clipped += bool(cut_edge[i, j])
                rest = box(E[i, j], N[i, j], E[i + 1, j + 1], N[i + 1, j + 1])
                if on_rim[i, j]:
                    rest = rest.intersection(self.limit)
                if cut_edge[i, j]:
                    rest = rest.difference(self.cut)
                for q in _triangles(rest):
                    b = len(V[m])
                    V[m] += [(e, n, zcell(i, j, e, n)) for e, n in q]
                    F[m].append((b, b + 1, b + 2))
                continue
            a, b_, c, d = vert(m, i, j), vert(m, i + 1, j), vert(m, i + 1, j + 1), vert(m, i, j + 1)
            F[m] += [(a, b_, c), (a, c, d)]
        if not self.cut.is_empty:  # ground skirt down the cut edge
            for poly in getattr(self.cut, "geoms", [self.cut]):
                for ring in [poly.exterior, *poly.interiors]:
                    pts = np.array(shapely.segmentize(LineString(ring.coords), 1.0).coords)
                    inside = np.hypot(pts[:, 0] - self.center[0], pts[:, 1] - self.center[1]) <= self.R
                    zr = np.asarray(self.ground(pts[:, 0], pts[:, 1]))
                    for k in range(len(pts) - 1):
                        if not (inside[k] and inside[k + 1]):
                            continue
                        (e0, n0), (e1, n1) = pts[k], pts[k + 1]
                        b = len(V["terrain"])
                        V["terrain"] += [
                            (e0, n0, zr[k]),
                            (e1, n1, zr[k + 1]),
                            (e1, n1, zr[k + 1] - SKIRT_M),
                            (e0, n0, zr[k] - SKIRT_M),
                        ]
                        F["terrain"] += [(b, b + 1, b + 2), (b, b + 2, b + 3)]
        for m in ("terrain", "scrub"):
            if F[m]:
                arr = np.array(V[m])
                verts = self.to_model(arr[:, :2], arr[:, 2])
                name = "Terrain (USGS 3DEP)" if m == "terrain" else "Land cover - scrub (OSM)"
                if self.site.cfg.get("terrain") == "flat":
                    name = "Ground (flat)" if m == "terrain" else name
                self.meshes.append(Mesh(name, m, verts, np.array(F[m]), {"kind": "terrain"}))
        self.info["terrain_cells_cut_at_site_edge"] = clipped

    def buildings(self):
        addr_of = lambda pt: next((p.address for p in self.parcels if p.polygon.contains(pt)), "")  # noqa: E731
        parcel_of = lambda pt: next((p.id for p in self.parcels if p.polygon.contains(pt)), "")  # noqa: E731
        default_h = float(
            (self.site.cfg.get("context") or {}).get("default_building_height_m", DEFAULT_HEIGHT_M)
        )
        nb = nd = 0
        skipped = []
        for w in self.ways:
            destroyed = "destroyed:building" in w.tags
            if ("building" not in w.tags and not destroyed) or not w.closed:
                continue
            poly = Polygon(w.points).buffer(0)
            if poly.is_empty or poly.geom_type != "Polygon" or not self.limit.contains(poly.centroid):
                continue
            c = poly.centroid
            if (self.lot is not None and self.lot.contains(c)) or poly.intersects(self.cut):
                skipped.append(w.id)
                continue
            t = w.tags
            try:
                h = (
                    float(str(t.get("height", "0")).split()[0])
                    or LEVEL_M * float(t.get("building:levels", 0))
                    or default_h
                )
            except ValueError:
                h = default_h
            if destroyed:
                h = 0.25
            ring = list(poly.exterior.coords)[:-1]
            if not poly.exterior.is_ccw:
                ring = ring[::-1]
            r = np.array(ring)
            gz = np.asarray(self.ground(np.r_[r[:, 0], c.x], np.r_[r[:, 1], c.y]))
            zb = gz.min() - 0.5
            zt = (gz.max() if destroyed else gz.mean()) + h
            tri = _triangles(Polygon(ring))
            pts = [p for q in tri for p in q]
            zs = [zt] * len(pts)
            for k in range(len(ring)):
                (x0, y0), (x1, y1) = ring[k], ring[(k + 1) % len(ring)]
                pts += [(x0, y0), (x1, y1), (x1, y1), (x0, y0), (x1, y1), (x0, y0)]
                zs += [zb, zb, zt, zb, zt, zt]
            V = self.to_model(pts, zs)
            addr = addr_of(c)
            extras = {
                "kind": "destroyed building" if destroyed else "building",
                "osm_id": w.id,
                "source": "OpenStreetMap",
            }
            if addr:
                extras["address"] = addr
            if pid := parcel_of(c):
                extras["parcel"] = pid
            if destroyed:
                extras["event"] = t.get("damage:event") or t.get("destroyed:building")
                name = f"{addr or 'Lot'} (building destroyed)"
                mat = "destroyed"
                nd += 1
            else:
                extras["height_m"] = round(h, 2)
                if t.get("start_date"):
                    extras["built"] = t["start_date"]
                name = addr or t.get("name") or "Building"
                mat = "building"
                nb += 1
            self.meshes.append(Mesh(name, mat, V, np.arange(len(V)).reshape(-1, 3), extras))
        self.info.update({"buildings": nb, "destroyed_building_pads": nd, "skipped_on_site": len(skipped)})

    def run(self) -> dict:
        shift = self.street_shift()
        self.info["osm_shift_m"] = [round(float(v), 3) for v in shift]
        self.roads(shift)
        self.terrain()
        self.buildings()
        self.info["trees_in_osm"] = len(self.trees)
        self.info["registered"] = self.f.registered
        self.info["datum_z0_elevation_m"] = self.z0
        return self.info


def build(site: Site, out: str | None = None, cut_lot: bool = False) -> dict:
    b = Builder(site, cut_lot=cut_lot)
    info = b.run()
    path = site.path(out or "context.glb")
    info["glb"] = write_glb(path, b.meshes)
    info["file"] = str(path)
    site.path("context.json").write_text(json.dumps(info, indent=1))
    return info


def lot_outline_model(site: Site) -> list | None:
    """the lot parcel in model coordinates (metres), for plotting"""
    f = Frame(site.center, site.cfg.get("registration"))
    lot = P.lot_polygon(site, P.load(site, f))
    if lot is None:
        return None
    polys = getattr(lot, "geoms", [lot])
    return [list(zip(*f.enu_to_model(*np.array(p.exterior.coords).T))) for p in polys]


__all__ = ["build", "Builder", "lot_outline_model"]
