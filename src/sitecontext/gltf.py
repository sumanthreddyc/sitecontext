"""Minimal glTF 2.0 binary (GLB) writer and reader - numpy only.

Meshes are passed around in the **model frame: metres, z up**. glTF is y up, so the writer maps
(x, y, z) -> (x, z, -y) and the reader maps back.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# name -> (sRGB colour, alpha, roughness); glTF stores linear colour, converted on write
MATERIALS: dict[str, tuple[str, float, float]] = {
    "terrain": ("#c9bfa5", 1.0, 1.0),
    "scrub": ("#9aa77a", 1.0, 1.0),
    "asphalt": ("#4b4c50", 1.0, 0.9),
    "paving": ("#b4b1aa", 1.0, 0.9),
    "dirt": ("#a88964", 1.0, 1.0),
    "building": ("#eeebe4", 1.0, 0.8),
    "destroyed": ("#cf8a4c", 1.0, 1.0),
    "lot": ("#3f9f5a", 1.0, 1.0),
}


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c: float) -> float:
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def hex_rgba(h: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """'#rrggbb' -> linear RGBA (for glTF baseColorFactor)"""
    h = h.lstrip("#")
    r, g, b = (srgb_to_linear(int(h[i : i + 2], 16) / 255) for i in (0, 2, 4))
    return (round(r, 4), round(g, 4), round(b, 4), alpha)


_FLOAT, _UINT32 = 5126, 5125
_COMPONENT = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


@dataclass
class Mesh:
    name: str
    material: str
    vertices: np.ndarray  # (n, 3) metres, z up
    faces: np.ndarray  # (m, 3) int
    extras: dict = field(default_factory=dict)
    rgba: tuple | None = None  # set by the reader

    def __post_init__(self):
        self.vertices = np.asarray(self.vertices, dtype=np.float64).reshape(-1, 3)
        self.faces = np.asarray(self.faces, dtype=np.int64).reshape(-1, 3)


def _pad(b: bytes, fill: bytes = b"\x00") -> bytes:
    return b + fill * ((4 - len(b) % 4) % 4)


def write_glb(path: str | Path, meshes: list[Mesh], generator: str = "sitecontext") -> dict:
    """Write meshes (one node each) to a GLB; returns triangle / vertex counts."""
    meshes = [m for m in meshes if len(m.faces)]
    used = sorted({m.material for m in meshes})
    mat_index = {name: i for i, name in enumerate(used)}
    gl: dict = {
        "asset": {"version": "2.0", "generator": generator},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(meshes)))}],
        "nodes": [],
        "meshes": [],
        "materials": [],
        "accessors": [],
        "bufferViews": [],
        "buffers": [],
    }
    for name in used:
        colour, alpha, rough = MATERIALS.get(name, ("#cccccc", 1.0, 0.9))
        rgba = hex_rgba(colour, alpha)
        m = {
            "name": name,
            "pbrMetallicRoughness": {
                "baseColorFactor": list(rgba),
                "metallicFactor": 0.0,
                "roughnessFactor": rough,
            },
        }
        if rgba[3] < 1:
            m["alphaMode"] = "BLEND"
        m["doubleSided"] = True
        gl["materials"].append(m)
    blob = bytearray()

    def add_view(data: bytes, target: int) -> int:
        off = len(blob)
        blob.extend(data)
        blob.extend(b"\x00" * ((4 - len(blob) % 4) % 4))
        gl["bufferViews"].append({"buffer": 0, "byteOffset": off, "byteLength": len(data), "target": target})
        return len(gl["bufferViews"]) - 1

    tris = verts = 0
    for i, m in enumerate(meshes):
        v = m.vertices
        p = np.column_stack([v[:, 0], v[:, 2], -v[:, 1]]).astype(np.float32)  # z up -> y up
        f = m.faces.astype(np.uint32)
        pv = add_view(p.tobytes(), 34962)
        iv = add_view(f.tobytes(), 34963)
        gl["accessors"].append(
            {
                "bufferView": pv,
                "componentType": _FLOAT,
                "count": len(p),
                "type": "VEC3",
                "min": p.min(0).tolist(),
                "max": p.max(0).tolist(),
            }
        )
        gl["accessors"].append(
            {"bufferView": iv, "componentType": _UINT32, "count": f.size, "type": "SCALAR"}
        )
        prim = {
            "attributes": {"POSITION": 2 * i},
            "indices": 2 * i + 1,
            "material": mat_index[m.material],
            "mode": 4,
        }
        gl["meshes"].append({"name": m.name, "primitives": [prim]})
        node = {"name": m.name, "mesh": i}
        if m.extras:
            node["extras"] = m.extras
        gl["nodes"].append(node)
        tris += len(f)
        verts += len(p)
    gl["buffers"].append({"byteLength": len(blob)})
    js = _pad(json.dumps(gl, separators=(",", ":")).encode(), b" ")
    bin_ = _pad(bytes(blob))
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(bin_))
    out += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(bin_), 0x004E4942) + bin_
    Path(path).write_bytes(out)
    return {"meshes": len(meshes), "triangles": int(tris), "vertices": int(verts)}


# ---------------------------------------------------------------------- reader
def _node_matrix(nd: dict) -> np.ndarray:
    if "matrix" in nd:
        return np.array(nd["matrix"], dtype=np.float64).reshape(4, 4).T  # column-major
    t = np.array(nd.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = nd.get("rotation", [0, 0, 0, 1])
    s = np.array(nd.get("scale", [1, 1, 1]), dtype=np.float64)
    r = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )
    m = np.eye(4)
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


def read_glb(path: str | Path) -> list[Mesh]:
    """All triangle primitives of the default scene, in world space, as model-frame (z up) meshes."""
    raw = Path(path).read_bytes()
    magic, version, _ = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or version != 2:
        raise ValueError(f"{path} is not a glTF 2.0 binary (.glb)")
    pos, js, bin_ = 12, None, b""
    while pos < len(raw):
        n, kind = struct.unpack_from("<II", raw, pos)
        chunk = raw[pos + 8 : pos + 8 + n]
        if kind == 0x4E4F534A:
            js = json.loads(chunk)
        elif kind == 0x004E4942:
            bin_ = chunk
        pos += 8 + n
    if js is None:
        raise ValueError(f"{path} has no JSON chunk")
    unsupported = set(js.get("extensionsRequired", [])) - {"KHR_materials_unlit"}
    if unsupported:
        raise ValueError(
            f"{path} needs {', '.join(sorted(unsupported))} (compressed glTF is not supported - export uncompressed)"
        )

    def accessor(i: int) -> np.ndarray:
        a = js["accessors"][i]
        dt = np.dtype(_COMPONENT[a["componentType"]])
        k = _NCOMP[a["type"]]
        if "bufferView" not in a:
            return np.zeros((a["count"], k))
        v = js["bufferViews"][a["bufferView"]]
        if v.get("buffer", 0) != 0:
            raise ValueError("external buffers are not supported - use a self-contained .glb")
        off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = v.get("byteStride") or dt.itemsize * k
        arr = np.ndarray((a["count"], k), dtype=dt, buffer=bin_, offset=off, strides=(stride, dt.itemsize))
        return arr.astype(np.float64 if dt == np.float32 else np.int64)

    out: list[Mesh] = []

    def visit(ni: int, parent: np.ndarray) -> None:
        nd = js["nodes"][ni]
        M = parent @ _node_matrix(nd)
        if "mesh" in nd:
            me = js["meshes"][nd["mesh"]]
            for k, prim in enumerate(me["primitives"]):
                if prim.get("mode", 4) != 4 or "POSITION" not in prim["attributes"]:
                    continue
                P = accessor(prim["attributes"]["POSITION"])
                Pw = (np.column_stack([P, np.ones(len(P))]) @ M.T)[:, :3]
                idx = accessor(prim["indices"]).ravel() if "indices" in prim else np.arange(len(P))
                rgba = (0.8, 0.8, 0.8, 1.0)
                mname = "default"
                if "material" in prim:
                    mat = js["materials"][prim["material"]]
                    rgba = tuple(mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", rgba))
                    mname = mat.get("name", f"material{prim['material']}")
                name = nd.get("name") or me.get("name") or f"mesh{nd['mesh']}"
                mesh = Mesh(
                    name if len(me["primitives"]) == 1 else f"{name}.{k}",
                    mname,
                    np.column_stack([Pw[:, 0], -Pw[:, 2], Pw[:, 1]]),  # y up -> z up
                    idx.reshape(-1, 3),
                    extras=dict(nd.get("extras") or {}),
                    rgba=rgba,
                )
                out.append(mesh)
        for c in nd.get("children", []):
            visit(c, M)

    scene = (
        js.get("scenes", [{}])[js.get("scene", 0)]
        if js.get("scenes")
        else {"nodes": range(len(js.get("nodes", [])))}
    )
    for ni in scene.get("nodes", []):
        visit(ni, np.eye(4))
    return out
