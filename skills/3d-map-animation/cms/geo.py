"""Geometry: datasets, projections (globe / flat Mercator), horizon clipping, camera paths."""
import io
import json
import lzma
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

DEG = math.pi / 180.0
R_EARTH = 6371.0088
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MERC_MAX = 85.0


# ---------------------------------------------------------------- basic math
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


def merc_y(lat):
    lat = np.clip(np.asarray(lat, dtype=np.float64), -MERC_MAX, MERC_MAX)
    return np.log(np.tan(math.pi / 4 + lat * DEG / 2))


def basis(lon0, lat0, bearing=0.0):
    """Rows: east (screen right), north (screen up), forward (toward viewer)."""
    f = ll2xyz(lon0, lat0)
    e = np.array([-math.sin(lon0 * DEG), math.cos(lon0 * DEG), 0.0])
    n = np.cross(f, e)
    if bearing:
        b = bearing * DEG
        e, n = math.cos(b) * e - math.sin(b) * n, math.sin(b) * e + math.cos(b) * n
    return np.stack([e, n, f])


# ---------------------------------------------------------------- datasets
_CACHE = {}


class Dataset:
    """A packed Natural Earth layer (polygons or lines)."""

    def __init__(self, name):
        z = _read_layer(name)
        self.name = name
        if "llq" in z:  # compact format: int32 deltas of microdegrees
            self.ll = np.cumsum(z["llq"].astype(np.int64), axis=0) * 1e-6
        else:
            self.ll = z["ll"].astype(np.float64)
        self.xyz = z["xyz"].astype(np.float64) if "xyz" in z else ll2xyz(self.ll[:, 0], self.ll[:, 1])
        self.off = z["off"].astype(np.int64)
        self.feat = z["feat"]
        self.hole = z["hole"] if "hole" in z else None
        self.seam = z["seam"].astype(bool) if "seam" in z else None
        self.cap_c = z["cap_c"].astype(np.float64)
        self.cap_r = z["cap_r"].astype(np.float64)
        self.meta = json.load(open(DATA / f"{name}.json", encoding="utf-8"))
        n = len(self.off) - 1
        self.n = n
        starts = self.off[:-1]
        self.lon_min = np.minimum.reduceat(self.ll[:, 0], starts)
        self.lon_max = np.maximum.reduceat(self.ll[:, 0], starts)
        self.lat_min = np.minimum.reduceat(self.ll[:, 1], starts)
        self.lat_max = np.maximum.reduceat(self.ll[:, 1], starts)
        self.rings_of = defaultdict(list)
        for i, f in enumerate(self.feat):
            self.rings_of[int(f)].append(i)

    def ring_ll(self, i):
        return self.ll[self.off[i]:self.off[i + 1]]

    def ring_xyz(self, i):
        return self.xyz[self.off[i]:self.off[i + 1]]

    def ring_seam(self, i):
        return self.seam[self.off[i]:self.off[i + 1]] if self.seam is not None else None


def dataset(name):
    if name not in _CACHE:
        _CACHE[name] = Dataset(name)
    return _CACHE[name]


def _read_layer(name):
    """Map layers ship as xz-compressed .npz files (tools/build_data.py); plain .npz also works."""
    p = DATA / f"{name}.npz.xz"
    if p.exists():
        return np.load(io.BytesIO(lzma.decompress(p.read_bytes())))
    return np.load(DATA / f"{name}.npz")


def lod_for(view):
    """Pick level of detail from screen resolution (km per pixel)."""
    kmpp = view.km_per_px()
    if kmpp > 9:
        return "110m"
    if kmpp > 1.6:
        return "50m"
    return "10m"


# ---------------------------------------------------------------- clipping (globe)
def _inter(vis, hid):
    """Intersection of segment vis->hid with the horizon plane z=0, on the unit circle."""
    t = vis[2] / (vis[2] - hid[2])
    p = vis + t * (hid - vis)
    h = math.hypot(p[0], p[1])
    if h < 1e-12:
        return np.array([1.0, 0.0])
    return np.array([p[0] / h, p[1] / h])


def _arc(p_out, hidden, p_in, step=2.0 * DEG):
    xy = np.vstack([p_out[None, :], hidden[:, :2], p_in[None, :]])
    a = np.unwrap(np.arctan2(xy[:, 1], xy[:, 0]))
    sweep = a[-1] - a[0]
    k = int(math.ceil(abs(sweep) / step))
    if k < 2:
        return np.zeros((0, 2))
    t = a[0] + sweep * np.linspace(0, 1, k + 1)[1:-1]
    return np.stack([np.cos(t), np.sin(t)], 1)


def clip_ring_globe(V):
    """Clip a closed ring (view coords, n x 3) to the visible hemisphere z > 0.

    Returns (m, 2) unit-disk coordinates (closed ring, horizon arcs inserted) or None.
    """
    z = V[:, 2]
    vis = z > 0.0
    nv = int(vis.sum())
    n = len(V)
    if nv == n:
        return V[:, :2]
    if nv == 0:
        return None
    starts = np.flatnonzero(vis & ~np.roll(vis, 1))
    ends = np.flatnonzero(vis & ~np.roll(vis, -1))
    if ends[0] < starts[0]:
        ends = np.roll(ends, -1)
    K = len(starts)
    out = []
    for k in range(K):
        s, e = int(starts[k]), int(ends[k])
        p_in = _inter(V[s], V[s - 1])
        run = V[s:e + 1] if e >= s else np.concatenate([V[s:], V[:e + 1]])
        p_out = _inter(V[e], V[(e + 1) % n])
        sn = int(starts[(k + 1) % K])
        h0, h1 = (e + 1) % n, (sn - 1) % n
        hidden = V[h0:h1 + 1] if h1 >= h0 else np.concatenate([V[h0:], V[:h1 + 1]])
        p_next = _inter(V[sn], V[(sn - 1) % n])
        out.append(np.vstack([p_in[None, :], run[:, :2], p_out[None, :], _arc(p_out, hidden, p_next)]))
    return np.vstack(out)


def clip_line_globe(V):
    """Split an open polyline (view coords) into visible pieces -> list of (m,2) unit coords."""
    vis = V[:, 2] > 0.0
    if vis.all():
        return [V[:, :2]]
    if not vis.any():
        return []
    pieces = []
    n = len(V)
    i = 0
    while i < n:
        if not vis[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and vis[j + 1]:
            j += 1
        seg = [V[i:j + 1, :2]]
        if i > 0:
            seg.insert(0, _inter(V[i], V[i - 1])[None, :])
        if j + 1 < n:
            seg.append(_inter(V[j], V[j + 1])[None, :])
        piece = np.vstack(seg)
        if len(piece) >= 2:
            pieces.append(piece)
        i = j + 1
    return pieces


def reduce_screen(sc, W, H, m=140.0, q=0.25, closed=True):
    """Shrink a screen-space ring/line without changing anything that is visible.

    Runs of points lying beyond the same side of the (margin-expanded) frame are collapsed to their
    end points: the removed chain and the replacement segment lie in the same outside half-plane, so
    fills and strokes inside the frame are unchanged. Then points are snapped to a q-pixel grid and
    consecutive duplicates dropped.
    """
    if sc is None or len(sc) < 2:
        return sc
    for bit, axis, lim, sign in ((1, 0, -m, -1), (2, 0, W + m, 1), (4, 1, -m, -1), (8, 1, H + m, 1)):
        n = len(sc)
        if n < 3:
            break
        b = (sc[:, axis] < lim) if sign < 0 else (sc[:, axis] > lim)
        if not b.any():
            continue
        if closed:
            if b.all():
                return None
            inner = b & np.roll(b, 1) & np.roll(b, -1)
        else:
            inner = np.zeros(n, bool)
            inner[1:-1] = b[1:-1] & b[:-2] & b[2:]
        if inner.any():
            sc = sc[~inner]
    g = np.round(sc / q)
    keep = np.ones(len(g), bool)
    keep[1:] = np.any(g[1:] != g[:-1], axis=1)
    out = g[keep] * q
    if closed and len(out) < 3:
        return None
    if not closed and len(out) < 2:
        return None
    return out


def chaikin(p, it=2, closed=True):
    """Corner-cutting smoothing (used only when zoomed in past the data's resolution)."""
    for _ in range(it):
        if len(p) < 3:
            return p
        if closed:
            a, b = p, np.roll(p, -1, axis=0)
            out = np.empty((2 * len(a), 2))
            out[0::2] = 0.75 * a + 0.25 * b
            out[1::2] = 0.25 * a + 0.75 * b
            p = out
        else:
            a, b = p[:-1], p[1:]
            mid = np.empty((2 * len(a), 2))
            mid[0::2] = 0.75 * a + 0.25 * b
            mid[1::2] = 0.25 * a + 0.75 * b
            p = np.vstack([p[:1], mid[1:-1], p[-1:]])
    return p


_MERGED = {}


# ---------------------------------------------------------------- views
class View:
    """Camera state for one frame.

    kind: 'globe' (orthographic) or 'flat' (Mercator). R = pixels per radian at the centre
    (globe radius in pixels for kind globe).
    """

    def __init__(self, kind, lon, lat, R, W, H, cy_frac=0.5, bearing=0.0):
        self.kind = kind
        self.lon = float(lon)
        self.lat = float(lat)
        self.R = float(R)
        self.W, self.H = W, H
        self.cx = W / 2.0
        self.cy = H * cy_frac
        self.bearing = bearing
        if kind == "globe":
            self.M = basis(self.lon, self.lat, bearing)
        else:
            self.lat = float(np.clip(self.lat, -80, 80))
            self.my0 = float(merc_y(self.lat))

    # scale helpers -------------------------------------------------
    def km_per_px(self):
        if self.kind == "globe":
            return R_EARTH / self.R
        return R_EARTH * math.cos(self.lat * DEG) / self.R

    def width_km(self):
        return self.km_per_px() * self.W

    # points ---------------------------------------------------------
    def project_ll(self, ll):
        """(n,2) lon/lat -> (n,2) screen, (n,) visible."""
        ll = np.asarray(ll, dtype=np.float64).reshape(-1, 2)
        if self.kind == "globe":
            v = ll2xyz(ll[:, 0], ll[:, 1]) @ self.M.T
            sc = np.stack([self.cx + self.R * v[:, 0], self.cy - self.R * v[:, 1]], 1)
            return sc, v[:, 2] > 0
        dl = (ll[:, 0] - self.lon + 180.0) % 360.0 - 180.0
        x = self.cx + self.R * dl * DEG
        y = self.cy - self.R * (merc_y(ll[:, 1]) - self.my0)
        return np.stack([x, y], 1), np.ones(len(ll), bool)

    def point(self, lon, lat):
        sc, vis = self.project_ll([[lon, lat]])
        return float(sc[0, 0]), float(sc[0, 1]), bool(vis[0])

    def unproject(self, sx, sy):
        if self.kind == "globe":
            x = (sx - self.cx) / self.R
            y = -(sy - self.cy) / self.R
            rr = x * x + y * y
            if rr >= 1:
                return None
            v = np.array([x, y, math.sqrt(1 - rr)]) @ self.M
            lon, lat = xyz2ll(v)
            return float(lon), float(lat)
        lon = self.lon + (sx - self.cx) / self.R / DEG
        my = self.my0 - (sy - self.cy) / self.R
        lat = (2 * math.atan(math.exp(my)) - math.pi / 2) / DEG
        return (lon + 180) % 360 - 180, lat

    # geometry -------------------------------------------------------
    def finish(self, sc, closed, smooth=True):
        """Screen-space post-processing shared by every projected ring or line."""
        sc = reduce_screen(sc, self.W, self.H, closed=closed)
        if sc is None:
            return None
        kmpp = self.km_per_px()
        if smooth and kmpp < 0.6 and len(sc) >= 3:
            sc = chaikin(sc, 3 if kmpp < 0.15 else 2, closed)
        return sc

    def rings(self, ds, ids, margin=8.0, min_px=0.25):
        """Project polygon rings of dataset `ds` (ring ids) -> list of screen arrays."""
        out = []
        ids = self.cull(ds, ids, margin, min_px)
        if self.kind == "globe":
            M = self.M.T
            for i in ids:
                V = ds.ring_xyz(i) @ M
                uv = clip_ring_globe(V)
                if uv is None:
                    continue
                sc = np.empty_like(uv)
                sc[:, 0] = self.cx + self.R * uv[:, 0]
                sc[:, 1] = self.cy - self.R * uv[:, 1]
                out.append(self.finish(sc, True))
        else:
            for i, k in ids:
                ll = ds.ring_ll(i)
                out.append(self.finish(self._flat_xy(ll, k), True))
        return [r for r in out if r is not None]

    def lines(self, ds, ids, margin=8.0, min_px=0.25, split_seam=False):
        """Project polylines (or ring outlines split at the antimeridian seam) -> list of screen arrays."""
        out = []
        ids = self.cull(ds, ids, margin, min_px)
        flat = self.kind != "globe"
        for item in ids:
            i, k = item if flat else (item, 0)
            if split_seam and ds.seam is not None:
                pieces = _split_ring_at_seam(ds.ring_ll(i), ds.ring_xyz(i), ds.ring_seam(i))
            elif ds.hole is not None:  # closed ring outline
                ll, xyz = ds.ring_ll(i), ds.ring_xyz(i)
                pieces = [(np.vstack([ll, ll[:1]]), np.vstack([xyz, xyz[:1]]))]
            else:
                pieces = [(ds.ring_ll(i), ds.ring_xyz(i))]
            for ll, xyz in pieces:
                if flat:
                    out.append(self.finish(self._flat_xy(ll, k), False))
                else:
                    for uv in clip_line_globe(xyz @ self.M.T):
                        sc = np.empty_like(uv)
                        sc[:, 0] = self.cx + self.R * uv[:, 0]
                        sc[:, 1] = self.cy - self.R * uv[:, 1]
                        out.append(self.finish(sc, False))
        return [r for r in out if r is not None]

    def _flat_xy(self, ll, k):
        x = self.cx + self.R * ((ll[:, 0] - self.lon) * DEG + 2 * math.pi * k)
        y = self.cy - self.R * (merc_y(ll[:, 1]) - self.my0)
        return np.stack([x, y], 1)

    def cull(self, ds, ids, margin, min_px):
        ids = np.asarray(ids, dtype=np.int64) if ids is not None else np.arange(ds.n)
        if len(ids) == 0:
            return []
        if self.kind == "globe":
            c = ds.cap_c[ids] @ self.M.T
            r = ds.cap_r[ids]
            rr = np.minimum(r, math.pi / 2)
            ok = c[:, 2] > -np.sin(rr) - 1e-9
            ok |= r >= math.pi / 2
            sx = self.cx + self.R * c[:, 0]
            sy = self.cy - self.R * c[:, 1]
            ext = self.R * 2 * np.sin(np.minimum(r, math.pi) / 2) + margin
            ok &= (sx + ext > 0) & (sx - ext < self.W) & (sy + ext > 0) & (sy - ext < self.H)
            ok &= self.R * r > min_px * 0.5
            return ids[ok]
        # flat: test copies k in -1..1
        res = []
        y0 = self.cy - self.R * (merc_y(ds.lat_max[ids]) - self.my0)
        y1 = self.cy - self.R * (merc_y(ds.lat_min[ids]) - self.my0)
        oky = (y1 + margin > 0) & (y0 - margin < self.H)
        for k in (-1, 0, 1):
            x0 = self.cx + self.R * ((ds.lon_min[ids] - self.lon) * DEG + 2 * math.pi * k)
            x1 = self.cx + self.R * ((ds.lon_max[ids] - self.lon) * DEG + 2 * math.pi * k)
            ok = oky & (x1 + margin > 0) & (x0 - margin < self.W)
            ok &= np.maximum(x1 - x0, y1 - y0) > min_px * 0.5
            res += [(int(i), k) for i in ids[ok]]
        return res

    def free_rings(self, ll_rings, closed=True):
        """Project arbitrary lon/lat rings/lines (not from a dataset)."""
        out = []
        for ll in ll_rings:
            ll = np.asarray(ll, dtype=np.float64)
            if self.kind == "globe":
                V = ll2xyz(ll[:, 0], ll[:, 1]) @ self.M.T
                pieces = [clip_ring_globe(V)] if closed else clip_line_globe(V)
                for uv in pieces:
                    if uv is None:
                        continue
                    out.append(self.finish(np.stack([self.cx + self.R * uv[:, 0], self.cy - self.R * uv[:, 1]], 1), closed, smooth=False))
            else:
                lon = np.unwrap(ll[:, 0] * DEG) / DEG
                mid = lon.mean()
                shift = round((self.lon - mid) / 360.0) * 360.0
                for k in (-1, 0, 1):
                    xy = self._flat_xy(np.stack([lon + shift, ll[:, 1]], 1), k)
                    if xy[:, 0].max() < -50 or xy[:, 0].min() > self.W + 50:
                        continue
                    out.append(self.finish(xy, closed, smooth=False))
        return [r for r in out if r is not None]

    def xyz_rings(self, xyz_rings, closed=True):
        """Project rings given as 3D unit vectors (used for rotated true-size shapes)."""
        if self.kind == "globe":
            out = []
            for X in xyz_rings:
                V = X @ self.M.T
                pieces = [clip_ring_globe(V)] if closed else clip_line_globe(V)
                for uv in pieces:
                    if uv is None:
                        continue
                    out.append(self.finish(np.stack([self.cx + self.R * uv[:, 0], self.cy - self.R * uv[:, 1]], 1), closed))
            return [r for r in out if r is not None]
        ll = []
        for X in xyz_rings:
            lon, lat = xyz2ll(X)
            ll.append(np.stack([lon, lat], 1))
        return self.free_rings(ll, closed)


def _split_ring_at_seam(ll, xyz, seam):
    """Split a closed ring into open pieces, dropping edges that lie on the ±180° cut."""
    n = len(ll)
    ll2 = np.vstack([ll, ll[:1]])
    xyz2 = np.vstack([xyz, xyz[:1]])
    if seam is None or not seam.any():
        return [(ll2, xyz2)]
    pieces = []
    # edges i -> i+1 ; seam[i] True means drop that edge
    start = int(np.flatnonzero(seam)[0]) + 1
    cur = [start % n]
    for s in range(1, n + 1):
        i = (start + s - 1) % n  # edge from i to i+1
        j = (i + 1) % n
        if seam[i]:
            if len(cur) >= 2:
                pieces.append(cur)
            cur = [j]
        else:
            cur.append(j)
    if len(cur) >= 2:
        pieces.append(cur)
    return [(ll[np.array(p)], xyz[np.array(p)]) for p in pieces]


# ---------------------------------------------------------------- camera
def width_to_R(width_km, W, lat=0.0, kind="globe"):
    if kind == "globe":
        return W * R_EARTH / width_km
    return W * R_EARTH * math.cos(lat * DEG) / width_km


def fit_view(lls, W, H, kind="globe", padding=0.18, frame_h=0.55):
    """Return (lon, lat, width_km) fitting all lon/lat points inside the frame."""
    lls = np.asarray(lls, dtype=np.float64).reshape(-1, 2)
    if kind == "globe":
        v = ll2xyz(lls[:, 0], lls[:, 1])
        c = v.mean(axis=0)
        if np.linalg.norm(c) < 1e-6:
            c = v[0]
        c /= np.linalg.norm(c)
        lon, lat = xyz2ll(c)
        M = basis(float(lon), float(lat))
        p = v @ M.T
        if (p[:, 2] <= 0.05).any():
            return float(lon), float(lat), globe_width_km(W)
        x = np.abs(p[:, 0]).max()
        y = np.abs(p[:, 1]).max()
        avail_x = (W / 2.0) * (1 - padding)
        avail_y = (H * frame_h / 2.0) * (1 - padding)
        R = min(avail_x / max(x, 1e-9), avail_y / max(y, 1e-9))
        R = max(R, W * 0.42)
        return float(lon), float(lat), W * R_EARTH / R
    lon = np.unwrap(lls[:, 0] * DEG) / DEG
    lo, hi = lon.min(), lon.max()
    my = merc_y(lls[:, 1])
    lat_c = (2 * math.atan(math.exp((my.min() + my.max()) / 2)) - math.pi / 2) / DEG
    dx = (hi - lo) * DEG
    dy = my.max() - my.min()
    avail_x = W * (1 - padding)
    avail_y = H * frame_h * (1 - padding)
    R = min(avail_x / max(dx, 1e-9), avail_y / max(dy, 1e-9))
    lon_c = ((lo + hi) / 2 + 180) % 360 - 180
    return float(lon_c), float(lat_c), W * R_EARTH * math.cos(lat_c * DEG) / R


def globe_width_km(W, fill=0.84):
    """width_km at which the whole globe spans `fill` of the frame width."""
    R = W * fill / 2.0
    return W * R_EARTH / R


def fly_path(c0, w0, c1, w1, rho=1.35, wmax=None):
    """Van Wijk & Nuij smooth zoom+pan. Returns f(s in 0..1) -> (lon, lat, width_km)."""
    v0, v1 = ll2xyz(*c0), ll2xyz(*c1)
    d = math.acos(float(np.clip(np.dot(v0, v1), -1, 1))) * R_EARTH
    rho2, rho4 = rho * rho, rho ** 4
    if d < 1e-6:
        S = math.log(w1 / w0) / rho if w0 != w1 else 0.0

        def f(s):
            w = w0 * math.exp(rho * s * S) if S else w0
            return c0[0], c0[1], min(w, wmax) if wmax else w
        return f
    b0 = (w1 * w1 - w0 * w0 + rho4 * d * d) / (2 * w0 * rho2 * d)
    b1 = (w1 * w1 - w0 * w0 - rho4 * d * d) / (2 * w1 * rho2 * d)
    r0 = math.log(math.sqrt(b0 * b0 + 1) - b0)
    r1 = math.log(math.sqrt(b1 * b1 + 1) - b1)
    S = (r1 - r0) / rho

    def f(s):
        ss = s * S
        coshr0 = math.cosh(r0)
        # u is the fraction of the way from c0 to c1 (as in d3.interpolateZoom)
        u = w0 / (rho2 * d) * (coshr0 * math.tanh(rho * ss + r0) - math.sinh(r0))
        w = w0 * coshr0 / math.cosh(rho * ss + r0)
        p = slerp(v0, v1, min(max(u, 0.0), 1.0))
        lon, lat = xyz2ll(p)
        if wmax:
            w = min(w, wmax)
        return float(lon), float(lat), w
    return f
