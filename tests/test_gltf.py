import json
import struct

import numpy as np
import pytest

from sitecontext.gltf import Mesh, read_glb, write_glb

BOX_V = np.array(
    [[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0], [0, 0, 3], [2, 0, 3], [2, 1, 3], [0, 1, 3]], float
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


def test_round_trip(tmp_path):
    p = tmp_path / "a.glb"
    stats = write_glb(
        p, [Mesh("box", "building", BOX_V, BOX_F, extras={"kind": "building"}), Mesh("empty", "lot", [], [])]
    )
    assert stats == {"meshes": 1, "triangles": 12, "vertices": 8}
    (m,) = read_glb(p)
    assert m.name == "box" and m.material == "building" and m.extras == {"kind": "building"}
    np.testing.assert_allclose(m.vertices, BOX_V, atol=1e-6)
    np.testing.assert_array_equal(m.faces, BOX_F)


def test_glb_is_valid_container(tmp_path):
    p = tmp_path / "a.glb"
    write_glb(p, [Mesh("box", "building", BOX_V, BOX_F)])
    raw = p.read_bytes()
    magic, version, length = struct.unpack_from("<III", raw)
    assert (magic, version, length) == (0x46546C67, 2, len(raw))
    n, kind = struct.unpack_from("<II", raw, 12)
    assert kind == 0x4E4F534A and n % 4 == 0
    js = json.loads(raw[20 : 20 + n])
    acc = js["accessors"][0]
    # y up in the file: model z (height 3) is glTF +Y
    assert acc["max"][1] == pytest.approx(3.0) and acc["min"][2] == pytest.approx(-1.0)


def _glb_with_node(tmp_path, node):
    """hand-written GLB: one triangle, the given node fields"""
    pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32).tobytes()
    gl = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "nodes": [{"children": [1], "translation": [10, 0, 0]}, {**node, "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos)}],
        "buffers": [{"byteLength": len(pos)}],
    }
    js = json.dumps(gl).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    raw = struct.pack("<III", 0x46546C67, 2, 28 + len(js) + len(pos))
    raw += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(pos), 0x004E4942) + pos
    p = tmp_path / "h.glb"
    p.write_bytes(raw)
    return p


def test_reader_applies_hierarchy_and_trs(tmp_path):
    # child rotated 90 deg about glTF Y, scaled 2, under a parent translated +10 in X
    s = np.sqrt(0.5)
    p = _glb_with_node(tmp_path, {"rotation": [0, s, 0, s], "scale": [2, 2, 2]})
    (m,) = read_glb(p)
    # glTF point (1,0,0) -> rotate about Y -> (0,0,-1) -> scale 2 -> (0,0,-2) -> +10 X -> (10,0,-2)
    # model frame z up: (x, -z, y) = (10, 2, 0)
    np.testing.assert_allclose(m.vertices[1], [10, 2, 0], atol=1e-6)
    np.testing.assert_array_equal(m.faces, [[0, 1, 2]])


def test_reader_rejects_compressed(tmp_path):
    p = _glb_with_node(tmp_path, {})
    raw = bytearray(p.read_bytes())
    n = struct.unpack_from("<I", raw, 12)[0]
    js = json.loads(raw[20 : 20 + n])
    js["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    new = json.dumps(js).encode()
    new += b" " * ((4 - len(new) % 4) % 4)
    rest = raw[20 + n :]
    raw = (
        struct.pack("<III", 0x46546C67, 2, 20 + len(new) + len(rest))
        + struct.pack("<II", len(new), 0x4E4F534A)
        + new
        + rest
    )
    p.write_bytes(raw)
    with pytest.raises(ValueError, match="compressed"):
        read_glb(p)
