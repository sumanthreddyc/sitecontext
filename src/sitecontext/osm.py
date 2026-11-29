"""Read the OpenStreetMap XML downloaded by ``fetch``."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .geo import Frame


@dataclass
class Way:
    id: str
    tags: dict[str, str]
    points: list[tuple[float, float]]  # ENU metres

    @property
    def closed(self) -> bool:
        return len(self.points) >= 4 and self.points[0] == self.points[-1]


def load(path: str | Path, frame: Frame) -> tuple[list[Way], list[tuple[float, float]]]:
    """(ways, tree nodes) in ENU metres"""
    root = ET.parse(path).getroot()
    ids, lats, lons, trees = [], [], [], []
    for n in root.iter("node"):
        ids.append(n.get("id"))
        lats.append(float(n.get("lat")))
        lons.append(float(n.get("lon")))
        if any(t.get("k") == "natural" and t.get("v") == "tree" for t in n.iter("tag")):
            trees.append(len(ids) - 1)
    e, n = frame.ll_to_enu(np.array(lats), np.array(lons))
    nodes = {i: (float(a), float(b)) for i, a, b in zip(ids, e, n)}
    ways = []
    for w in root.iter("way"):
        tags = {t.get("k"): t.get("v") for t in w.iter("tag")}
        pts = [nodes[nd.get("ref")] for nd in w.iter("nd") if nd.get("ref") in nodes]
        if len(pts) >= 2:
            ways.append(Way(w.get("id"), tags, pts))
    return ways, [(float(e[i]), float(n[i])) for i in trees]
