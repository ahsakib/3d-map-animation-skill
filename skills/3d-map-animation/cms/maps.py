"""Reads the map. Every file in data/ is plain text, and data/README.md says what is in it."""
import csv
import functools
import json
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent.parent / "data"


def read(kind):
    """All files of one kind together: country code -> content, in the order of world3d.json."""
    out = {}
    for f in sorted(DATA.glob(f"{kind}-*.json")):
        out.update(json.loads(f.read_text(encoding="utf-8")))
    return out


def follow(steps, width):
    """Rows of numbers from a list in which every row is written as the difference from the row before."""
    return np.cumsum(np.array(steps, np.int64).reshape(-1, width), axis=0)


def outlines(detail):
    """Points, triangles and border rings of all countries in one list each, one country after the other."""
    triangles, first = read(f"triangles-{detail}"), 0
    out = {"vfirst": [0], "points": [], "triangles": [], "rings": [], "keep": []}
    for k, (code, c) in enumerate(read(f"borders-{detail}").items()):
        points = follow(c["points"], 2)
        out["points"].append(points)
        out["triangles"].append(follow(triangles[code], 1).reshape(-1, 3) + first)
        out["rings"] += [(first + start, count, k, hole) for start, count, hole in c["rings"]]
        total = sum(count for _, count, _ in c["rings"])
        keep = np.full(total, "lines" not in c)
        if "lines" in c:
            keep[follow(c["lines"], 1).ravel()] = True
        out["keep"].append(keep)
        first += len(points)
        out["vfirst"].append(first)
    return {k: np.array(v) if k in ("vfirst", "rings") else np.concatenate(v) for k, v in out.items()}


@functools.lru_cache(maxsize=None)
def names(layer):
    """Names, codes and label positions of the countries of one Natural Earth layer."""
    return json.loads((DATA / f"{layer}.json").read_text(encoding="utf-8"))


def places():
    """Towns with their position and population."""
    out = []
    for f in sorted(DATA.glob("places-*.csv")):
        with open(f, encoding="utf-8", newline="") as text:
            for p in csv.DictReader(text):
                out.append({**p, "ascii": p["ascii"] or p["name"], "lon": float(p["lon"]), "lat": float(p["lat"]), "pop": int(p["pop"])})
    return out
