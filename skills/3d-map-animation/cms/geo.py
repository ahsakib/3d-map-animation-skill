"""Geometry on the globe."""
import math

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
