import re
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pytest

from sitecontext.cli import main
from sitecontext.context import build
from sitecontext.earth import export
from sitecontext.gltf import Mesh, write_glb

BOX_V = np.array(
    [[0, 0, 0], [10, 0, 0], [10, 8, 0], [0, 8, 0], [0, 0, 6], [10, 0, 6], [10, 8, 6], [0, 8, 6]], float
)
BOX_F = np.array(
    [
        [0, 2, 1],
        [0, 3, 2],
        [4, 5, 6],
        [4, 6, 7],
        [0, 1, 5],
        [0, 5, 4],
        [1, 2, 6],
        [1, 6, 5],
        [2, 3, 7],
        [2, 7, 6],
        [3, 0, 4],
        [3, 4, 7],
    ]
)


def kml_of(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        kml = z.read("doc.kml").decode()
        daes = [z.read(n).decode() for n in names if n.endswith(".dae")]
    return kml, daes


def test_export_registered_model(demo_site, tmp_path):
    demo_site.cfg.update(
        {
            "registration": {
                "north_bearing_deg": 25.0,
                "anchor_model_m": [0, 0],
                "anchor_latlon": [34.0501, -118.5199],
            },
            "datum": {"z0_elevation_m": 120.0},
            "geoid": {"geoid18_m": -35.49, "egm96_m": -35.86},
        }
    )
    demo_site.cfg.pop("terrain")
    demo_site.save()
    house = tmp_path / "house.glb"
    write_glb(house, [Mesh("house", "building", BOX_V, BOX_F)])
    st = export(demo_site, house, name="Demo")
    kml, daes = kml_of(st["file"])
    ET.fromstring(kml)  # well-formed
    assert st["altitude_mode"] == "absolute" and st["altitude_m"] == pytest.approx(120.37)
    assert "<heading>25.0000</heading>" in kml
    assert "<latitude>34.050100000</latitude>" in kml and "<longitude>-118.519900000</longitude>" in kml
    (dae,) = daes
    root = ET.fromstring(dae)
    ns = {"c": "http://www.collada.org/2005/11/COLLADASchema"}
    assert root.find(".//c:up_axis", ns).text == "Z_UP"
    tri = root.find(".//c:triangles", ns)
    assert tri.get("count") == "12"
    assert "<transparency>" not in dae  # opaque: Earth Pro reads transparency inverted


def test_export_context_unregistered_flat(demo_site):
    build(demo_site)
    st = export(demo_site, None, with_context=True)
    kml, daes = kml_of(st["file"])
    assert st["altitude_mode"] == "relativeToGround"
    assert len(daes) == 1 and "<visibility>1</visibility>" in kml  # only layer -> visible


def test_dae_splits_large_meshes(tmp_path):
    from sitecontext.earth import write_dae

    n = 70000
    V = np.random.default_rng(0).random((n, 3))
    F = np.arange(n - n % 3).reshape(-1, 3)
    parts = write_dae(tmp_path / "x.dae", [("m", (1, 1, 1, 0.5), V, F)])
    txt = (tmp_path / "x.dae").read_text()
    assert parts == 2 and "<transparency><float>0.500</float></transparency>" in txt
    counts = [int(c) for c in re.findall(r'accessor source="#g\d+pa" count="(\d+)"', txt)]
    assert max(counts) <= 60000 and sum(counts) == len(F) * 3


def test_cli_earth_needs_input(demo_site, capsys):
    assert main(["earth", str(demo_site.root)]) == 2
    assert "nothing to export" in capsys.readouterr().err
