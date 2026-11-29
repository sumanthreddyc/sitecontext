import json

import numpy as np

from sitecontext.cli import main
from sitecontext.config import Site
from sitecontext.context import build
from sitecontext.gltf import read_glb


def by_kind(meshes):
    out = {}
    for m in meshes:
        out.setdefault(m.extras.get("kind"), []).append(m)
    return out


def test_build_flat(demo_site):
    info = build(demo_site)
    assert info["buildings"] == 1 and info["destroyed_building_pads"] == 1 and info["skipped_on_site"] == 1
    k = by_kind(read_glb(demo_site.path("context.glb")))
    (nb,) = k["building"]
    assert nb.extras["address"] == "1 Nb St" and nb.extras["height_m"] == 7.5
    assert abs(nb.vertices[:, 2].max() - 7.5) < 1e-3
    (pad,) = k["destroyed building"]
    assert pad.vertices[:, 2].max() < 0.3 and pad.extras["event"] == "fire"
    road = next(m for m in k["road"] if m.name == "Test St")
    assert abs(road.vertices[:, 2].mean() - 0.08) < 1e-3  # on flat ground, just above it
    assert "path" in k
    (terrain,) = k["terrain"]
    r = np.hypot(terrain.vertices[:, 0], terrain.vertices[:, 1])
    assert r.max() <= 100 + 2 * 1.5
    assert json.loads(demo_site.path("context.json").read_text())["roads"] == 2


def test_cut_lot_leaves_a_hole(demo_site):
    build(demo_site, cut_lot=True)
    meshes = read_glb(demo_site.path("context.glb"))
    terrain = [m for m in meshes if m.extras.get("kind") == "terrain"][0]
    c = terrain.vertices[terrain.faces].mean(axis=1)
    on_ground = c[:, 2] > -1  # not the skirt
    inside = (np.abs(c[:, 0]) < 11.5) & (np.abs(c[:, 1] - 10) < 11.5) & on_ground
    assert not inside.any()
    assert (c[:, 2] < -1).any()  # the skirt is there


def test_registered_output_is_in_model_frame(demo_site):
    demo_site.cfg["registration"] = {
        "north_bearing_deg": 90.0,
        "anchor_model_m": [0, 0],
        "anchor_latlon": list(demo_site.center),
    }
    demo_site.save()
    build(demo_site)
    nb = [m for m in read_glb(demo_site.path("context.glb")) if m.extras.get("kind") == "building"][0]
    # the neighbour is 40 m east, 10 m north of the center; model +Y = east, +X = south
    c = nb.vertices.mean(axis=0)
    assert abs(c[1] - 40) < 1.0 and abs(c[0] + 10) < 1.0


def test_sloped_terrain_and_road_profile(demo_site, sloped_dem):
    sloped_dem(demo_site, slope=0.1)
    build(Site.load(demo_site.root))
    k = by_kind(read_glb(demo_site.path("context.glb")))
    (terrain,) = k["terrain"]
    zt = terrain.vertices[:, 2]
    assert zt.max() - zt.min() > 15  # ~0.1 * 200 m
    road = next(m for m in k["road"] if m.name == "Test St")
    assert np.corrcoef(road.vertices[:, 0], road.vertices[:, 2])[0, 1] > 0.95  # follows the slope


def test_cli_build(demo_site, capsys):
    assert main(["build", str(demo_site.root)]) == 0
    assert "1 buildings" in capsys.readouterr().out


def test_check_plot(demo_site):
    import pytest

    pytest.importorskip("matplotlib")
    build(demo_site)
    assert main(["check", str(demo_site.root)]) == 0
    png = demo_site.path("check.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 10_000
