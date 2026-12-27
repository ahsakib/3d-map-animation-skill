"""Geometry on the globe."""
import math
import struct

import numpy as np

DEG = math.pi / 180.0
R_EARTH = 6371.0088


def ll2xyz(lon, lat):
    lon = np.asarray(lon, dtype=np.float64) * DEG
    lat = np.asarray(lat, dtype=np.float64) * DEG
    c = np.cos(lat)
    return np.stack([c * np.cos(lon), c * np.sin(lon), np.sin(lat)], axis=-1)


def xyz2ll(v):
    v = np.asarray(v, dtype=np.float64)
    lon = np.arctan2(v[..., 1], v[..., 0]) / DEG
    lat = np.arcsin(np.clip(v[..., 2], -1.0, 1.0)) / DEG
    return lon, lat


def gc_km(a, b):
    """Great-circle distance in km between two (lon, lat) points."""
    va, vb = ll2xyz(*a), ll2xyz(*b)
    return float(np.arccos(np.clip(np.dot(va, vb), -1, 1)) * R_EARTH)


def slerp(a, b, t):
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    d = float(np.clip(np.dot(a, b), -1, 1))
    om = math.acos(d)
    if om < 1e-9:
        return a.copy()
    s = math.sin(om)
    return (math.sin((1 - t) * om) / s) * a + (math.sin(t * om) / s) * b


def basis(lon0, lat0, bearing=0.0):
    """Rows: east (screen right), north (screen up), forward (toward viewer)."""
    f = ll2xyz(lon0, lat0)
    e = np.array([-math.sin(lon0 * DEG), math.cos(lon0 * DEG), 0.0])
    n = np.cross(f, e)
    if bearing:
        b = bearing * DEG
        e, n = math.cos(b) * e - math.sin(b) * n, math.sin(b) * e + math.cos(b) * n
    return np.stack([e, n, f])


# ---------------------------------------------------------------- skia path packing
def pack_path(rings, closed=True, fill_type=0):
    """Build a skia.Path from a list of (n,2) screen arrays via the serialized format (fast)."""
    import skia
    rings = [r for r in rings if r is not None and len(r) >= (3 if closed else 2)]
    path = skia.Path()
    if not rings:
        return path
    pts = np.concatenate(rings).astype(np.float32)
    verbs = []
    for r in rings:
        v = np.ones(len(r) + (1 if closed else 0), np.uint8)
        v[0] = 0
        if closed:
            v[-1] = 5
        verbs.append(v)
    verbs = np.concatenate(verbs)
    hdr = struct.pack("<4i", (fill_type << 8) | 5, len(pts), 0, len(verbs))
    raw = hdr + pts.tobytes() + verbs.tobytes()
    raw += b"\0" * ((-len(raw)) % 4)
    if path.readFromMemory(raw) == 0:
        raise RuntimeError("path build failed")
    return path


def path_contours(path):
    """Split a line-only skia.Path into (n,2) float arrays, one per contour (closed ones repeat the start)."""
    raw = bytes(path.writeToMemory())
    hdr = struct.unpack("<4i", raw[:16])
    npts, nconic, nverbs = hdr[1], hdr[2], hdr[3]
    pts = np.frombuffer(raw, np.float32, npts * 2, 16).reshape(-1, 2).astype(np.float64)
    vo = 16 + npts * 8 + nconic * 4
    verbs = np.frombuffer(raw, np.uint8, nverbs, vo)
    out, cur, k = [], [], 0
    for vb in verbs:
        if vb == 0:
            if len(cur) >= 2:
                out.append(np.array(cur))
            cur = [pts[k]]
            k += 1
        elif vb == 1:
            cur.append(pts[k])
            k += 1
        elif vb == 5:
            if cur:
                cur.append(cur[0])
                out.append(np.array(cur))
            cur = []
        else:
            raise ValueError("unexpected curve in path")
    if len(cur) >= 2:
        out.append(np.array(cur))
    return out
