"""Export a model (and optionally the context) as a KMZ for Google Earth Pro.

The model is any self-contained GLB in the **model frame** (metres; glTF y-up, so model +Y is glTF -Z),
the same frame the registration and the property lines use.

Placement
  * Location: the lat / lon of the model origin (from the registration).
  * Heading: the bearing of model +Y. A KML model's +Y points north at heading 0, clockwise positive.
  * Altitude: ``absolute`` = EGM96 sea level, which is what Google Earth uses. The site datum is NAVD88
    (USGS terrain), so altitude = z0 + (GEOID18 - EGM96). Without geoid heights or terrain the model
    is placed ``relativeToGround``.
  * Imagery offset: Google's aerial photo agrees with OpenStreetMap (traced from imagery) more than
    with county parcels. When ``build`` snapped OSM onto the model street, the model is moved by the
    opposite shift so it lands on the photo (override: ``earth.imagery_nudge_m`` [east, north];
    ``--no-nudge`` = pure parcel placement).

Google Earth Pro quirks handled: COLLADA ``<transparency>`` is read inverted (1 = invisible), so
opaque materials carry none; every effect is double-sided; meshes are split at 60k vertices.
Google Earth on the web does not show KML 3D models - use Earth Pro.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from .config import Site, SiteError
from .geo import Frame
from .gltf import Mesh, linear_to_srgb, read_glb

MAX_VERTS = 60000


def _merge_by_colour(meshes: list[Mesh]) -> list[tuple[str, tuple, np.ndarray, np.ndarray]]:
    groups: dict = {}
    for m in meshes:
        lin = m.rgba or (0.6, 0.6, 0.6, 1.0)  # glTF colours are linear; COLLADA viewers expect sRGB
        rgba = (*(round(linear_to_srgb(float(c)), 3) for c in lin[:3]), round(float(lin[3]), 3))
        groups.setdefault((m.material, rgba), []).append(m)
    out = []
    for (name, rgba), ms in groups.items():
        V, F, n = [], [], 0
        for m in ms:
            V.append(m.vertices)
            F.append(m.faces + n)
            n += len(m.vertices)
        out.append((name, rgba, np.vstack(V), np.vstack(F)))
    return out


def write_dae(path: Path, groups) -> int:
    eff, mats, geos, nodes, gi = [], [], [], [], 0
    for k, (name, rgba, V, F) in enumerate(groups):
        r, g, b, a = rgba
        tr = (
            f"<transparency><float>{1 - a:.3f}</float></transparency>" if a < 0.99 else ""
        )  # Earth Pro: inverted
        eff.append(
            f'<effect id="e{k}"><profile_COMMON><technique sid="c"><lambert><diffuse><color>{r:.3f} {g:.3f} {b:.3f} 1</color>'
            f'</diffuse>{tr}</lambert></technique><extra><technique profile="GOOGLEEARTH"><double_sided>1</double_sided>'
            "</technique></extra></profile_COMMON></effect>"
        )
        mats.append(f'<material id="m{k}" name="{escape(name)}"><instance_effect url="#e{k}"/></material>')
        start = 0
        while start < len(F):
            used: dict = {}
            fs = []
            for tri in F[start:]:
                if len(used) + sum(1 for v in tri if v not in used) > MAX_VERTS:
                    break
                for v in tri:
                    used.setdefault(int(v), len(used))
                fs.append([used[int(v)] for v in tri])
                start += 1
            P = V[np.array(sorted(used, key=used.get))]
            pa = " ".join(f"{x:.4f}" for x in P.ravel())
            ia = " ".join(map(str, np.array(fs).ravel()))
            geos.append(
                f'<geometry id="g{gi}"><mesh><source id="g{gi}p"><float_array id="g{gi}pa" count="{P.size}">{pa}</float_array>'
                f'<technique_common><accessor source="#g{gi}pa" count="{len(P)}" stride="3"><param name="X" type="float"/>'
                '<param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>'
                f'<vertices id="g{gi}v"><input semantic="POSITION" source="#g{gi}p"/></vertices>'
                f'<triangles material="mt" count="{len(fs)}"><input semantic="VERTEX" source="#g{gi}v" offset="0"/>'
                f"<p>{ia}</p></triangles></mesh></geometry>"
            )
            nodes.append(
                f'<node id="n{gi}"><instance_geometry url="#g{gi}"><bind_material><technique_common>'
                f'<instance_material symbol="mt" target="#m{k}"/></technique_common></bind_material></instance_geometry></node>'
            )
            gi += 1
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">'
        '<asset><unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>'
        f"<library_effects>{''.join(eff)}</library_effects><library_materials>{''.join(mats)}</library_materials>"
        f"<library_geometries>{''.join(geos)}</library_geometries>"
        f'<library_visual_scenes><visual_scene id="s">{"".join(nodes)}</visual_scene></library_visual_scenes>'
        '<scene><instance_visual_scene url="#s"/></scene></COLLADA>',
        encoding="utf-8",
    )
    return gi


def export(
    site: Site,
    model: str | Path | None,
    out: str | Path | None = None,
    with_context: bool = False,
    nudge: bool = True,
    name: str | None = None,
) -> dict:
    reg = site.cfg.get("registration")
    if not reg:
        print(
            "[earth] WARNING: not registered - the model origin is placed at the site center, model +Y north"
        )
    f = Frame(site.center, reg)
    layers: list[tuple[str, list[Mesh], bool]] = []
    if model:
        mp = Path(model)
        if not mp.exists():
            raise SiteError(f"model {mp} not found")
        layers.append((mp.stem, read_glb(mp), True))
    if with_context:
        cp = site.path("context.glb")
        if not cp.exists():
            raise SiteError("context.glb not found - run `sitecontext build` first")
        layers.append(("Context", read_glb(cp), False))
    if not layers:
        raise SiteError("nothing to export: give --model and/or --with-context")

    shift = [0.0, 0.0]
    earth_cfg = site.cfg.get("earth") or {}
    if nudge:
        if earth_cfg.get("imagery_nudge_m"):
            shift = [float(v) for v in earth_cfg["imagery_nudge_m"]]
        elif site.path("context.json").exists():
            s = json.loads(site.path("context.json").read_text()).get("osm_shift_m", [0, 0])
            shift = [-float(s[0]), -float(s[1])]
    e0, n0 = f.model_to_enu(0.0, 0.0)
    lat, lon = (float(v) for v in f.enu_to_ll(e0 + shift[0], n0 + shift[1]))
    gd = site.cfg.get("geoid") or {}
    has_datum = site.cfg.get("terrain") != "flat" and ("datum" in site.cfg or "z0_elevation" in site.model)
    if has_datum and "geoid18_m" in gd and "egm96_m" in gd:
        mode, alt = "absolute", site.z0_elevation_m + (gd["geoid18_m"] - gd["egm96_m"])
    elif has_datum:
        mode, alt = "absolute", site.z0_elevation_m
        print("[earth] no geoid heights - altitude may be off by ~1 m")
    else:
        mode, alt = "relativeToGround", 0.0
    heading = f.bearing

    out = Path(out) if out else site.path(f"{name or 'site'}.kmz")
    tmp = site.path(".earth")
    tmp.mkdir(exist_ok=True)
    stats: dict = {"layers": {}}
    placemarks = []
    all_v = []
    for k, (lname, meshes, visible) in enumerate(layers):
        groups = [g for g in _merge_by_colour(meshes) if len(g[3])]
        if not groups:
            continue
        dae = tmp / f"layer{k}.dae"
        n = write_dae(dae, groups)
        stats["layers"][lname] = {"triangles": int(sum(len(g[3]) for g in groups)), "meshes": n}
        if visible or len(layers) == 1:
            all_v.append(np.vstack([g[2] for g in groups]))
        placemarks.append(
            f"<Placemark><name>{escape(lname)}</name><visibility>{1 if visible or len(layers) == 1 else 0}</visibility><Model>"
            f"<altitudeMode>{mode}</altitudeMode><Location><longitude>{lon:.9f}</longitude><latitude>{lat:.9f}</latitude>"
            f"<altitude>{alt:.3f}</altitude></Location><Orientation><heading>{heading:.4f}</heading><tilt>0</tilt><roll>0</roll>"
            f"</Orientation><Scale><x>1</x><y>1</y><z>1</z></Scale><Link><href>models/layer{k}.dae</href></Link></Model></Placemark>"
        )
    V = np.vstack(all_v)
    cx, cy = (V[:, 0].min() + V[:, 0].max()) / 2, (V[:, 1].min() + V[:, 1].max()) / 2
    ce, cn = f.model_to_enu(cx, cy)
    clat, clon = (float(v) for v in f.enu_to_ll(ce + shift[0], cn + shift[1]))
    size = float(max(np.ptp(V[:, 0]), np.ptp(V[:, 1]), 20.0))
    title = escape(name or site.cfg.get("address") or "site")
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f"<name>{title}</name><open>1</open><description>Made with sitecontext. In Google Earth Pro, untick Layers &gt; "
        "3D Buildings: the photo mesh shows what stands on the site today.</description>"
        f"<LookAt><longitude>{clon:.7f}</longitude><latitude>{clat:.7f}</latitude><altitude>{(alt if mode == 'absolute' else 0) + 5:.1f}</altitude>"
        f"<heading>{(heading + 140) % 360:.1f}</heading><tilt>62</tilt><range>{2.5 * size:.0f}</range>"
        f"<altitudeMode>{mode}</altitudeMode></LookAt>{''.join(placemarks)}</Document></kml>"
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", kml)
        for k in range(len(layers)):
            p = tmp / f"layer{k}.dae"
            if p.exists():
                z.write(p, f"models/layer{k}.dae")
                p.unlink()
    tmp.rmdir()
    stats.update(
        {
            "file": str(out),
            "lat": lat,
            "lon": lon,
            "altitude_m": round(alt, 3),
            "altitude_mode": mode,
            "heading_deg": round(heading, 4),
            "imagery_nudge_m": [round(v, 2) for v in shift],
            "MB": round(out.stat().st_size / 1e6, 2),
        }
    )
    return stats
