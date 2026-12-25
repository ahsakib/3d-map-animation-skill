"""The 3D world: every country as a block that can carry its flag, rise, glow or sink, on a flat map or a globe.

Countries (geometry), View3D (camera) and WorldRenderer (OpenGL drawing). What each country looks like at a given
moment comes from elements3d.py. Lengths are in Earth radii: 1.0 = 6,371 km. The flat map is an Equal Earth map, so
areas are true; it is 5.41 wide.
"""
import functools
import io
import json
import lzma
import math
import re

import numpy as np
import skia

from . import geo, lean
from .gl import (BACK, BLEND, CLAMP, COLOR_BIT, CULL, CW, DEPTH_BIT, DEPTH_TEST, DRAW_FB, FRAMEBUFFER, FRONT,
                 MULTISAMPLE, OFFSET_FILL, READ_FB, STRIP, TRIANGLES, Mesh, Program, Texture, framebuffer, gl, info,
                 init, look_at, multisampled, normalize, orthographic, perspective, read_pixels)

DEG = math.pi / 180
EARTH_KM = 6371.0
MAP_WIDTH = 5.4125
FOV_TAN = math.tan(18 * DEG)   # half of the vertical field of view
SHADOW_SIZE = 3072
FLAG_W, FLAG_H = 360, 240


def equal_earth(lon, lat):
    """Equal Earth projection (Savric, Patterson and Jenny, 2018): degrees -> x, y in Earth radii."""
    a1, a2, a3, a4 = 1.340264, -0.081106, 0.000893, 0.003796
    lon, lat = np.asarray(lon, float) * DEG, np.asarray(lat, float) * DEG
    t = np.arcsin(math.sqrt(3) / 2 * np.sin(lat))
    t2 = t * t
    t6 = t2 ** 3
    x = 2 * math.sqrt(3) * lon * np.cos(t) / (3 * (9 * a4 * t6 * t2 + 7 * a3 * t6 + 3 * a2 * t2 + a1))
    return np.stack([x, t * (a1 + a2 * t2 + t6 * (a3 + a4 * t2))], -1)


# ---------------------------------------------------------------- geometry
class Countries:
    """240 countries and territories from Natural Earth, already cut into triangles, with their flags."""

    def __init__(self, file="world3d"):
        z = np.load(io.BytesIO(lzma.decompress((geo.DATA / (file + ".npz.xz")).read_bytes())))
        self.meta = json.load(open(geo.DATA / "world3d.json", encoding="utf-8"))
        self.n = n = len(self.meta)
        self.index = {m["code"]: i for i, m in enumerate(self.meta)}
        self.un = np.array([m["un"] for m in self.meta])
        self.wall = np.array([m["wall"] for m in self.meta], np.float32)
        self.main = np.array([m["main"] for m in self.meta])          # centre of the biggest part, unit vector
        lon, lat = geo.xyz2ll(self.main)
        self.main_flat = equal_earth(lon, lat)
        vfirst, tfirst, rings = z["vfirst"], z["tfirst"], z["rings"]
        self.ll = np.cumsum(z["llq"].astype(np.int64), 0) * 1e-5
        self.dir = geo.ll2xyz(self.ll[:, 0], self.ll[:, 1])
        self.flat = equal_earth(self.ll[:, 0], self.ll[:, 1])
        self.country = np.repeat(np.arange(n), np.diff(vfirst))
        self.vfirst = vfirst
        tri = np.cumsum(z["triq"].astype(np.int64)).reshape(-1, 3)
        self.tri = tri + np.repeat(vfirst[:-1], np.diff(tfirst))[:, None]
        self.uv = self._flag_uv()
        self._outline(rings, np.unpackbits(z["keep"])[: rings[:, 1].sum()].astype(bool))
        # small islands far from the main land (Hawaii, the Andamans, Réunion) stay on the ground: no needles in the sea
        self.islet = np.isin(np.arange(len(rings)), [r for m in self.meta for r in m.get("islets", ())])
        outer = np.flatnonzero(rings[:, 3] == 0)
        parts = np.diff(np.append(rings[outer, 0], len(self.ll)))
        self.owner = self.country + 0.25 * np.repeat(self.islet[outer], parts)  # number of the country, + 0.25 on an islet

    def _flag_uv(self):
        """Flag coordinates: each flag covers the main part of its country, seen from straight above."""
        c = np.array([m["center"] for m in self.meta])
        e = np.cross([0, 0, 1.0], c)
        e /= np.linalg.norm(e, axis=1)[:, None]
        nn = np.cross(c, e)
        k, v = self.country, self.dir
        s = np.sqrt(2 / np.maximum(1 + (v * c[k]).sum(1), 1e-9))
        mid = np.array([m["uvmid"] for m in self.meta])[k]
        size = np.array([m["uvsize"] for m in self.meta])[k]
        return np.stack([0.5 + (s * (v * e[k]).sum(1) - mid[:, 0]) / size[:, 0],
                         0.5 - (s * (v * nn[k]).sum(1) - mid[:, 1]) / size[:, 1]], 1)

    def _outline(self, rings, keep):
        """Walls and border lines from the coast and border rings (start, length, country, is hole)."""
        starts = np.concatenate([[0], np.cumsum(rings[:-1, 1])])
        a = np.concatenate([np.arange(s, s + c) for s, c in rings[:, :2]])
        b = np.concatenate([np.roll(np.arange(s, s + c), -1) for s, c in rings[:, :2]])
        self.rings = [(int(s), int(c), int(k)) for s, c, k, hole in rings]
        area = np.add.reduceat(self.ll[a, 0] * self.ll[b, 1] - self.ll[b, 0] * self.ll[a, 1], starts)
        sign = np.repeat(np.where((area > 0) == (rings[:, 3] == 0), 1.0, -1.0), rings[:, 1])
        seam = lambda p, q: (np.abs(self.ll[p, 0]) > 179.9) & (np.abs(self.ll[q, 0]) > 179.9)  # the map's edge
        normal = np.cross(self.dir[b] - self.dir[a], self.dir[a] + self.dir[b])
        normal *= (sign / (np.linalg.norm(normal, axis=1) + 1e-12))[:, None]
        ok = ~seam(a, b)
        self.wall_a, self.wall_b, self.wall_n = a[ok], b[ok], normal[ok]
        la, lb = [], []
        for (s, c), off in zip(rings[:, :2], starts):  # simplified outlines for the thin border lines
            i = s + np.flatnonzero(keep[off:off + c])
            la.append(i)
            lb.append(np.roll(i, -1))
        la, lb = np.concatenate(la), np.concatenate(lb)
        ok = ~seam(la, lb)
        self.line_a, self.line_b = la[ok], lb[ok]
        box = [(self.ll[s:s + c].min(0), self.ll[s:s + c].max(0)) for s, c, _ in self.rings]
        self.ring_min, self.ring_max = np.array([p for p, _ in box]), np.array([q for _, q in box])

    def main_points(self, i):
        """Longitude and latitude along the main part of country i (France without its overseas regions)."""
        s = slice(*self.vfirst[i:i + 2])
        inside = ((self.uv[s] > -0.02) & (self.uv[s] < 1.02)).all(1)
        points = self.ll[s][inside]
        return points[:: max(1, len(points) // 400)]

    def covers(self, i, points, outline):
        """Which of the points lie in country i, its islets left out.
        outline: self.flat for points on the flat map, self.ll for degrees."""
        hits = np.zeros(len(points), int)
        x, y = points[:, :1], points[:, 1:]
        for (s, c, k), islet in zip(self.rings, self.islet):
            if k != i or islet:
                continue
            a = outline[s:s + c]
            if (a.max(0) < points.min(0)).any() or (a.min(0) > points.max(0)).any():
                continue
            a = a[np.append(np.any(a[1:] != a[:-1], axis=1), True)]
            b = np.roll(a, -1, 0)
            cross = (a[:, 1] > y) != (b[:, 1] > y)
            slope = (b[:, 0] - a[:, 0]) / np.where(a[:, 1] == b[:, 1], 1, b[:, 1] - a[:, 1])
            hits += (cross & (x < slope * (y - a[:, 1]) + a[:, 0])).sum(1)
        return hits % 2 == 1

    @functools.lru_cache(maxsize=512)
    def at(self, lon, lat):
        """Index of the country under a point (None at sea), and whether the point is on one of its islets."""
        p = np.array([lon, lat])
        inside = {}
        for r in np.flatnonzero(((self.ring_min <= p) & (self.ring_max >= p)).all(1)):
            s, c, k = self.rings[r]
            x, y = self.ll[s:s + c, 0], self.ll[s:s + c, 1]
            x2, y2 = np.roll(x, -1), np.roll(y, -1)
            cross = (y > lat) != (y2 > lat)
            hits = np.count_nonzero(lon < (x2[cross] - x[cross]) * (lat - y[cross]) / (y2[cross] - y[cross]) + x[cross])
            if hits % 2 and self.islet[r]:
                return k, True
            inside[k] = inside.get(k, 0) + hits
        return next((k for k, hits in inside.items() if hits % 2), None), False


@functools.lru_cache(maxsize=1)
def countries():
    return Countries()


# ---------------------------------------------------------------- flags
def _svg_path(text):
    b = skia.PathBuilder() if hasattr(skia, "PathBuilder") else skia.Path()
    x = y = 0.0
    for cmd, args in re.findall(r"([MLHVQCZ])([^MLHVQCZ]*)", text):
        v = [float(q) for q in re.findall(r"-?\d*\.?\d+", args)]
        if cmd == "Z":
            b.close()
            continue
        step = {"M": 2, "L": 2, "H": 1, "V": 1, "Q": 4, "C": 6}[cmd]
        for i in range(0, len(v), step):
            q = v[i:i + step]
            if cmd == "H":
                q = [q[0], y]
            elif cmd == "V":
                q = [x, q[0]]
            if cmd == "M" and i == 0:
                b.moveTo(*q)
            elif cmd == "Q":
                b.quadTo(*q)
            elif cmd == "C":
                b.cubicTo(*q)
            else:
                b.lineTo(*q)
            x, y = q[-2:]
    return b.detach() if hasattr(b, "detach") else b


@functools.lru_cache(maxsize=1)
def _flag_shapes():
    return json.loads(lzma.decompress((geo.DATA / "flags.json.xz").read_bytes()))


def has_flag(code):
    return code in _flag_shapes()


@functools.lru_cache(maxsize=300)
def flag_image(code):
    """One flag as a skia image (drawn from vector shapes, so it stays sharp)."""
    layers = [(skia.Color(*c), _svg_path(d)) for c, d in _flag_shapes()[code]]
    box = layers[0][1].computeTightBounds()
    for _, p in layers[1:]:
        box.join(p.computeTightBounds())
    inset = 0.035  # crop the rounded corners of the source artwork
    left, right = box.left() + box.width() * inset, box.right() - box.width() * inset
    top, bottom = box.top() + box.height() * inset, box.bottom() - box.height() * inset
    surface = skia.Surface.MakeRaster(skia.ImageInfo.Make(FLAG_W, FLAG_H, skia.kRGBA_8888_ColorType,
                                                          skia.kPremul_AlphaType))
    c = surface.getCanvas()
    c.clear(layers[0][0])
    c.translate(0, FLAG_H)
    c.scale(FLAG_W / (right - left), -FLAG_H / (bottom - top))  # the source y axis points up
    c.translate(-left, -top)
    for color, path in layers:
        c.drawPath(path, skia.Paint(Color=color, AntiAlias=True))
    return surface.makeImageSnapshot()


# ---------------------------------------------------------------- camera
class View3D:
    """Perspective camera over the flat map or the globe. Offers the same point() call as the 2D View, so pins,
    labels and callouts work in 3D scenes. heights lifts a point to the top of the country below it."""
    kind = "3d"

    def __init__(self, st, W, H, heights=None):
        self.W, self.H, self.st = W, H, st
        self.globe = st["surface"] == "globe"
        self.heights = heights
        self.width, self.tan = st["w"] / EARTH_KM, FOV_TAN
        self.low = min(0.008, 0.012 * self.width)  # thickness of a country without a tower, in Earth radii
        d = self.width / (2 * FOV_TAN * W / H)
        tilt, turn = st["tilt"] * DEG, st["turn"] * DEG
        if self.globe:
            n = geo.ll2xyz(st["lon"], st["lat"])
            east = normalize(np.cross([0, 0, 1.0], n)) if abs(n[2]) < 0.99999 else np.array([0, 1.0, 0])
            ahead = east * math.sin(turn) + np.cross(n, east) * math.cos(turn)
            target = n
        else:
            n = np.array([0, 0, 1.0])
            ahead = np.array([math.sin(turn), math.cos(turn), 0])
            target = np.array([st["x"], st["y"], 0.0])
        self.eye = target + d * (math.cos(tilt) * n - math.sin(tilt) * ahead)
        up = math.cos(tilt) * ahead + math.sin(tilt) * n
        self.V = look_at(self.eye, target, up)
        near = max(0.02, d * 0.02)
        self.VP = perspective(FOV_TAN, W / H, near, d + 40, 2 * st["map_y"] - 1) @ self.V
        right, screen_up, back = self.V[0, :3], self.V[1, :3], self.V[2, :3]
        self.light = normalize(-0.45 * right + 0.5 * screen_up + 0.85 * back) if self.globe \
            else normalize(-0.6 * right + 0.3 * screen_up + 0.75 * back)

    def km_per_px(self):
        return self.st["w"] / self.W

    def project(self, p):
        """World points (n, 3) -> pixels (n, 2) and a flag: in front of the camera and not behind the globe."""
        p = np.atleast_2d(p)
        q = np.c_[p, np.ones(len(p))] @ self.VP.T
        w = np.maximum(q[:, 3], 1e-6)
        xy = np.stack([(q[:, 0] / w * 0.5 + 0.5) * self.W, (q[:, 1] / w * 0.5 + 0.5) * self.H], 1)
        ok = q[:, 3] > 0.01
        if self.globe:  # hidden when the line of sight passes through the Earth before it reaches the point
            ray = p - self.eye
            u = -(ray @ self.eye) / (ray * ray).sum(1)
            nearest = np.linalg.norm(self.eye + np.clip(u, 0, 1)[:, None] * ray, axis=1)
            ok &= (u >= 1) | (nearest > 0.999)
        return xy, ok

    def ground(self, lon, lat):
        """-> (position on the sphere or the map plane, height of the country at that place)."""
        k, islet = None, False
        if self.heights is not None:
            k, islet = countries().at(round(float(lon), 4), round(float(lat), 4))
        p = geo.ll2xyz(lon, lat) if self.globe else np.array([*equal_earth(lon, lat), 0.0])
        high = 0.0 if k is None else float(self.heights[k])
        return p, min(high, self.low) if islet else high

    def between(self, a, b, u, rise):
        """Points at the fractions u of the way from a to b (results of ground()), lifted by rise."""
        height = a[1] + (b[1] - a[1]) * u + rise
        if self.globe:
            return np.array([geo.slerp(a[0], b[0], q) for q in u]) * (1 + height)[:, None]
        line = a[0] + (b[0] - a[0]) * u[:, None]
        line[:, 2] = height
        return line

    def point(self, lon, lat):
        """Pixel position of a place, on top of its country, and whether the camera sees it."""
        p, h = self.ground(lon, lat)
        xy, ok = self.project(p * (1 + h) if self.globe else p + [0, 0, h])
        return float(xy[0, 0]), float(xy[0, 1]), bool(ok[0])

    def country_top(self, i, height):
        """Pixel position of the top of country i."""
        c = countries()
        p = c.main[i] * (1 + height) if self.globe else np.array([*c.main_flat[i], height])
        xy, ok = self.project(p)
        return float(xy[0, 0]), float(xy[0, 1]), bool(ok[0])

    def hider(self, i, heights, there):
        """The country whose block stands between the camera and the top of country i, or None."""
        c, high = countries(), heights[i]
        p = c.main[i] * (1 + high) if self.globe else np.array([*c.main_flat[i], high])
        line = self.eye + (p - self.eye) * np.linspace(0, 1, 800, endpoint=False)[:, None]
        above = np.linalg.norm(line, axis=1) - 1 if self.globe else line[:, 2]
        where = np.stack(geo.xyz2ll(line), -1) if self.globe else line[:, :2]
        for j in np.argsort(-heights):
            if heights[j] <= high:
                return None
            under = above < heights[j]
            if j != i and there[j] and under.any() and c.covers(j, where[under], c.ll if self.globe else c.flat).any():
                return int(j)


# ---------------------------------------------------------------- shaders
PLACE = """
uniform mat4 uVP; uniform float uGlobe, uLow; uniform sampler2D uState;
vec4 state(int country, int row) { return texelFetch(uState, ivec2(country, row), 0); }
float top(float owner) { float h = state(int(owner + 0.5), 0).x; return fract(owner) > 0.1 ? min(h, uLow) : h; }
vec3 place(vec3 dir, vec2 flatPos, float height, out vec3 up) {
  up = uGlobe > 0.5 ? dir : vec3(0, 0, 1);
  return uGlobe > 0.5 ? dir * (1.0 + height) : vec3(flatPos, height);
}
"""
LIGHT = """
uniform vec3 uLight, uEye; uniform float uAmbient, uShadowOn; uniform mat4 uLightVP; uniform sampler2DShadow uShadow;
float diffuse(vec3 n) { return uAmbient + (1.05 - uAmbient) * max(dot(n, uLight), 0.0); }
float sun(vec3 p) {
#ifdef GLOBE
  return 1.0;
#endif
  if (uShadowOn <= 0.0) return 1.0;
  vec3 c = (uLightVP * vec4(p, 1)).xyz * 0.5 + 0.5; c.z -= 0.0016;
  float s = 0.0, k = 1.3 / float(textureSize(uShadow, 0).x);
#ifdef LEAN
  s = texture(uShadow, c) * 2.0;
  for (int i = 0; i < 4; i++) s += texture(uShadow, vec3(c.xy + (vec2(i & 1, i >> 1) - 0.5) * 3.6 * k, c.z)) * 1.5;
  return mix(1.0, s / 8.0, uShadowOn);
#else
  for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++) s += texture(uShadow, vec3(c.xy + vec2(i, j) * k, c.z));
  return mix(1.0, s / 25.0, uShadowOn);
#endif
}
"""
TOP_V = PLACE + """
layout(location=0) in vec3 aDir; layout(location=1) in vec2 aFlat; layout(location=2) in vec2 aUV;
layout(location=3) in float aOwner;
out vec3 vPos, vUp; out vec2 vUV; flat out int vCountry;
void main() {
  vCountry = int(aOwner + 0.5); vUV = aUV;
  vPos = place(aDir, aFlat, top(aOwner), vUp);
  gl_Position = uVP * vec4(vPos, 1);
}"""
TOP_F = LIGHT + """
in vec3 vPos, vUp; in vec2 vUV; flat in int vCountry; out vec4 color;
uniform sampler2D uState; uniform sampler2DArray uFlags; uniform vec3 uLand, uRim;
void main() {
  vec4 s = texelFetch(uState, ivec2(vCountry, 0), 0), tint = texelFetch(uState, ivec2(vCountry, 1), 0);
  float layer = texelFetch(uState, ivec2(vCountry, 2), 0).a;
#ifndef LEAN
  if (s.z < 0.01) discard;
#endif
  vec3 flag = texture(uFlags, vec3(vUV, max(layer, 0.0))).rgb;
  vec3 c = layer < -0.5 ? uLand : mix(uLand, flag * 1.03, s.y);
  c = mix(c, tint.rgb, tint.a);
  vec3 n = normalize(vUp);
  c = c * diffuse(n) * mix(0.42, 1.0, sun(vPos + n * 0.004)) + c * s.w;
#ifndef FLAT
  c += uRim * pow(1.0 - max(dot(n, normalize(uEye - vPos)), 0.0), 3.0);
#endif
  color = vec4(c, s.z);
}"""
WALL_V = PLACE + """
layout(location=0) in vec4 aDir; layout(location=1) in vec4 aNormal; layout(location=2) in vec2 aFlat;
out vec3 vPos, vNormal; out float vLevel; flat out int vCountry;
void main() {
  vCountry = int(aNormal.w + 0.5); vLevel = aDir.w;
  vec3 up; vPos = place(aDir.xyz, aFlat, top(aNormal.w) * aDir.w, up);
  vec3 east = normalize(vec3(-aDir.y, aDir.x, 1e-5)), north = cross(aDir.xyz, east);
  vNormal = uGlobe > 0.5 ? aNormal.xyz : normalize(vec3(dot(aNormal.xyz, east), dot(aNormal.xyz, north), 0));
  gl_Position = uVP * vec4(vPos, 1);
}"""
WALL_F = LIGHT + """
in vec3 vPos, vNormal; in float vLevel; flat in int vCountry; out vec4 color; uniform sampler2D uState;
uniform vec3 uLand;
void main() {
  vec4 s = texelFetch(uState, ivec2(vCountry, 0), 0), tint = texelFetch(uState, ivec2(vCountry, 1), 0);
#ifndef LEAN
  if (s.z < 0.01) discard;
#endif
  vec3 n = normalize(vNormal), c = mix(uLand * 0.8, texelFetch(uState, ivec2(vCountry, 2), 0).rgb, s.y);
  c = mix(c, tint.rgb, tint.a);
  float d = (0.42 + 0.62 * (dot(n, uLight) * 0.5 + 0.5)) * mix(0.55, 1.06, vLevel) * mix(0.72, 1.0, sun(vPos + n * 0.004));
  color = vec4(c * d * 1.05 + c * s.w, s.z);
}"""
SEA_F = LIGHT + """
in vec2 uv; out vec4 color; uniform vec3 uSea, uDeep, uFog, uTop, uRay, uRayX, uRayY; uniform float uGrid; uniform mat4 uVP;
void main() {
  vec3 ray = uRay + (uv.x * 2.0 - 1.0) * uRayX + (uv.y * 2.0 - 1.0) * uRayY;
  vec3 p = vec3(uEye.xy - ray.xy * uEye.z / min(ray.z, -1e-5), 0.0);
  float r = length(p.xy / vec2(4.6, 2.6));
  vec3 c = mix(uSea, uDeep, smoothstep(0.0, 1.0, r));
  vec2 u = p.xy * 2.5, g = abs(fract(u - 0.5) - 0.5) / max(fwidth(u), 1e-6);
  c += (1.0 - min(min(g.x, g.y), 1.0)) * uGrid * exp(-length(uEye - p) * 0.12);
  c *= mix(0.62, 1.0, sun(p + vec3(0, 0, 0.003)));
  bool inside = ray.z < -1e-5 && max(abs(p.x), abs(p.y)) < 16.0;
  vec4 q = uVP * vec4(p, 1); float depth = q.z / q.w;  // half a pixel deeper, so that coasts keep smooth edges
  depth = clamp((depth + 0.5 * fwidth(depth)) * 0.5 + 0.5, 0.0, 1.0); c = mix(c, uFog, smoothstep(1.0, 2.6, r));
#ifdef LEAN  // the sky in the same step
  gl_FragDepth = inside ? depth : 0.99999; color = vec4(inside ? c : mix(uTop, uFog, uv.y), 1.0);
#else
  gl_FragDepth = inside ? depth : 1.0; color = vec4(c, inside ? 1.0 : 0.0);
#endif
}"""
BALL_V = """
layout(location=0) in vec3 aDir; uniform mat4 uVP; uniform float uRadius; out vec3 vPos, vDir;
void main() { vDir = aDir; vPos = aDir * uRadius; gl_Position = uVP * vec4(vPos, 1); }"""
BALL_F = LIGHT + """
in vec3 vPos, vDir; out vec4 color; uniform vec3 uSea, uDeep, uRim; uniform float uGrid;
void main() {
  vec3 n = normalize(vDir), v = normalize(uEye - vPos), h = normalize(uLight + v);
  vec3 c = mix(uDeep, uSea, 0.45 + 0.35 * n.z * n.z);
  vec2 u = vec2(atan(n.y, n.x) / 6.2831853 + 0.5, 0.5 - asin(clamp(n.z, -1.0, 1.0)) / 3.14159265) * vec2(24, 12);
  vec2 g = abs(fract(u - 0.5) - 0.5) / max(fwidth(u), 1e-5);
  if (abs(n.z) < 0.985) c += (1.0 - min(min(g.x, g.y), 1.0)) * uGrid;
  c = c * diffuse(n) + 0.18 * pow(max(dot(n, h), 0.0), 60.0);
  color = vec4(c + uRim * pow(1.0 - max(dot(n, v), 0.0), 3.0), 1);
}"""
AIR_F = """
in vec3 vPos, vDir; out vec4 color; uniform vec3 uEye, uAir; uniform float uAirAlpha;
void main() {
  float r = clamp(-dot(normalize(vDir), normalize(uEye - vPos)), 0.0, 1.0);
  color = vec4(uAir, uAirAlpha * pow(r, 2.6) * 2.2);
}"""
LINE_V = PLACE + """
layout(location=0) in vec3 aDir; layout(location=1) in vec3 bDir; layout(location=2) in vec2 aFlat;
layout(location=3) in vec2 bFlat; layout(location=4) in float aOwner;
uniform vec3 uEye; uniform vec2 uSize; uniform float uWidth; uniform vec4 uLine; out vec4 vColor; out float vSide;
void main() {
  vec4 s = state(int(aOwner + 0.5), 0); vec3 na, nb; float h = top(aOwner) + 0.0016;
  vec3 a = place(aDir, aFlat, h, na), b = place(bDir, bFlat, h, nb);
  gl_Position = vec4(0, 0, -5, 1); vColor = vec4(0); vSide = 0.0;
  if (s.z < 0.5 || abs(aFlat.x - bFlat.x) > 1.0 || (uGlobe > 0.5 && dot(na, uEye - a) < 0.0)) return;
  vec4 A = uVP * vec4(a, 1), B = uVP * vec4(b, 1);
  if (A.w < 0.01 || B.w < 0.01) return;
  vec2 d = (B.xy / B.w - A.xy / A.w) * uSize; float len = length(d); d = len > 1e-4 ? d / len : vec2(1, 0);
  vSide = float(gl_VertexID & 1) * 2.0 - 1.0; float end = (gl_VertexID & 2) > 0 ? 1.0 : -1.0;
  vec4 P = (gl_VertexID & 2) > 0 ? B : A;
  P.xy += (vec2(-d.y, d.x) * vSide * uWidth + d * end * uWidth * 0.35) / uSize * P.w;
  gl_Position = P; vColor = uLine;
}"""
LINE_F = """
in vec4 vColor; in float vSide; out vec4 color;
void main() { color = vec4(vColor.rgb, vColor.a * smoothstep(1.0, 0.62, abs(vSide))); }"""
QUAD_V = """
out vec2 uv;
void main() { uv = vec2(gl_VertexID & 1, gl_VertexID >> 1); gl_Position = vec4(uv * 2.0 - 1.0, 0, 1); }"""
SKY_F = """
in vec2 uv; out vec4 color; uniform vec3 uTop, uBottom; uniform float uStars; uniform vec2 uSize;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
void main() {
  vec3 c = mix(uTop, uBottom, uv.y); vec2 p = uv * uSize / uSize.y * 46.0, cell = floor(p);
  float h = hash(cell); vec2 q = fract(p) - 0.5 - (vec2(hash(cell + 7.0), hash(cell + 13.0)) - 0.5) * 0.7;
  if (h > 0.82) c += uStars * (h - 0.82) * 4.0 * smoothstep(0.09, 0.0, length(q)) * vec3(0.8, 0.9, 1.0);
  color = vec4(c, 1);
}"""
BLUR_F = """
in vec2 uv; out vec4 color; uniform sampler2D uTex; uniform vec2 uStep; uniform float uFrom;
void main() {
  vec3 sum = vec3(0); float w = 0.0;
  for (int i = -6; i <= 6; i++) {
    float k = exp(-float(i * i) / 14.0); vec3 c = texture(uTex, uv + uStep * float(i)).rgb;
    if (uFrom > 0.0) c = max(c - uFrom, 0.0) * 1.4;
    sum += c * k; w += k;
  }
  color = vec4(sum / w, 1);
}"""
POST_F = """
in vec2 uv; out vec4 color; uniform sampler2D uTex, uNear, uFar; uniform float uBloom;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec3 c = texture(uTex, uv).rgb + uBloom * (texture(uNear, uv).rgb * 0.6 + texture(uFar, uv).rgb * 0.75);
  c = mix(vec3(dot(c, vec3(0.3, 0.59, 0.11))), c, 1.1);
  c = mix(c, 1.0 - exp(-c * 1.6), smoothstep(0.75, 1.6, max(c.r, max(c.g, c.b))) * 0.55);
  color = vec4(c + (hash(gl_FragCoord.xy) - 0.5) / 255.0, 1);
}"""


NOTHING = "void main() {}"
SHADERS = {"tops": (TOP_V, TOP_F), "walls": (WALL_V, WALL_F), "sea": (QUAD_V, SEA_F), "ball": (BALL_V, BALL_F),
           "air": (BALL_V, AIR_F), "lines": (LINE_V, LINE_F), "sky": (QUAD_V, SKY_F), "blur": (QUAD_V, BLUR_F),
           "post": (QUAD_V, POST_F), "tops depth": (TOP_V, NOTHING), "walls depth": (WALL_V, NOTHING)}


def _sphere(n=96):
    theta, phi = np.linspace(0, math.pi, n + 1), np.linspace(-math.pi, math.pi, 2 * n + 1)
    t, p = np.meshgrid(theta, phi, indexing="ij")
    v = np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], -1).reshape(-1, 3)
    i = (np.arange(n)[:, None] * (2 * n + 1) + np.arange(2 * n)).ravel()
    w = 2 * n + 1
    return v, np.stack([i, i + 1, i + w, i + 1, i + w + 1, i + w], 1)


# ---------------------------------------------------------------- drawing
class WorldRenderer:
    """Draws one frame of the 3D world into memory. Create one per process and reuse it."""

    def __init__(self, w, h):
        init()
        self.w, self.h = w, h
        c = self.data = countries()
        self.lean = info["software"]  # no graphics card: fewer triangles, simpler shaders
        if not self.lean:
            self._meshes(c)
        self.ball, self.quad = Mesh([_sphere()[0]], _sphere()[1]), Mesh()
        self.programs = {}
        codes = [m["code"] for m in c.meta if has_flag(m["code"])]
        order = {code: i for i, code in enumerate(codes)}
        self.layer = np.array([order.get(m["code"], -1) for m in c.meta], np.float32)
        flags = [flag_image(code).toarray(colorType=skia.kRGBA_8888_ColorType) for code in codes]
        self.flags = Texture(FLAG_W, FLAG_H, "rgba8", flags, layers=len(codes), mipmap=True)
        self.state = Texture(c.n, 3, "rgba32f", np.zeros((3, c.n, 4), np.float32), linear=False)
        self.shadow = Texture(SHADOW_SIZE, SHADOW_SIZE, "depth", shadow=True)
        self.shadow_fb = framebuffer(depth=self.shadow)
        self.no_shadow = Texture(1, 1, "depth", shadow=True)  # bound while the real one is being drawn
        self.main_fb = multisampled(w, h)
        self.hdr = Texture(w, h, "rgba16f")
        self.hdr_fb = framebuffer(self.hdr)
        sizes = [(max(w // 4, 8), max(h // 4, 8))] * 2 + [(max(w // 16, 4), max(h // 16, 4))] * 2
        self.blur = [Texture(x, y, "rgba16f") for x, y in sizes]
        self.blur_fb = [framebuffer(t) for t in self.blur]
        self.out = Texture(w, h, "rgba8")
        self.out_fb = framebuffer(self.out)
        gl.Enable(MULTISAMPLE)

    def program(self, name, globe=False):
        """A shader program, made when it is first used. Without a graphics card the globe and the flat map have their own,
        with only the steps that each needs."""
        key = name, globe and self.lean
        if key not in self.programs:
            define = "#define LEAN\n#define " + ("GLOBE\n" if globe else "FLAT\n") if self.lean else ""
            self.programs[key] = Program(name, *SHADERS[name], define)
        return self.programs[key]

    def _meshes(self, c):
        self.tops = Mesh([c.dir, c.flat, c.uv, c.owner], c.tri)
        a, b, m = c.wall_a, c.wall_b, len(c.wall_a)
        corner = np.stack([a, b, b, a], 1).ravel()
        level = np.tile([0.0, 0.0, 1.0, 1.0], m)[:, None]
        self.walls = Mesh([np.c_[c.dir[corner], level], np.c_[np.repeat(c.wall_n, 4, 0), c.owner[corner]], c.flat[corner]],
                          (4 * np.arange(m)[:, None] + [[0, 1, 2, 0, 2, 3]]).reshape(-1, 3))
        a, b = c.line_a, c.line_b
        self.lines = Mesh(instances=[c.dir[a], c.dir[b], c.flat[a], c.flat[b], c.owner[a]])

    def render(self, view, world, look):
        """view: View3D, world: elements3d.World (what every country looks like), look: colours from the style."""
        gl.Enable(DEPTH_TEST)
        gl.Enable(BLEND)
        gl.BlendFuncSeparate(0x0302, 0x0303, 0, 1)
        gl.DepthMask(1)
        self.state.update(np.stack([np.c_[world.height, world.flag, world.alpha, world.glow], world.tint,
                                    np.c_[self.data.wall, self.layer]]).astype(np.float32))
        light_vp = np.eye(4)
        if self.lean:
            level = lean.pick(view, self.h)
            self.tops, self.walls, self.lines = level.tops, level.walls, level.lines
        if not view.globe:
            light_vp = self._shadow_map(view, world)
        if self.lean:
            level.select(view.VP, world, view.low, view.globe, view.eye)
        self.state.bind(0)
        self.flags.bind(1)
        self.shadow.bind(2)
        common = dict(uVP=view.VP, uGlobe=float(view.globe), uLow=view.low, uState=0, uFlags=1, uShadow=2, uLight=view.light,
                      uEye=view.eye, uAmbient=0.86 if view.globe else 0.8, uLightVP=light_vp,
                      uShadowOn=0.0 if view.globe else 0.85, uLand=look["land"], uRim=(0, 0, 0))
        gl.BindFramebuffer(FRAMEBUFFER, self.main_fb)
        gl.Viewport(0, 0, self.w, self.h)
        gl.Clear(COLOR_BIT | DEPTH_BIT)
        if view.globe or not self.lean:
            gl.Disable(DEPTH_TEST)
            self.program("sky", view.globe).use(uTop=look["sky"][0], uBottom=look["sky"][1], uSize=(self.w, self.h),
                                                uStars=float(look["stars"]) if view.globe else 0.0)
            self.quad.draw(STRIP)
            gl.Enable(DEPTH_TEST)
        if not view.globe:  # one ray per pixel: macOS lost parts of a sea made of triangles
            x, y, middle = np.linalg.inv(view.VP[[0, 1, 3], :3]).T
            if self.lean:
                gl.Disable(BLEND)
            self.program("sea").use(**common, uRay=middle, uRayX=x, uRayY=y, uSea=look["sea"], uDeep=look["deep"],
                                    uTop=look["sky"][0], uFog=look["sky"][1], uGrid=float(look["grid"]))
            self.quad.draw(STRIP)
            gl.Enable(BLEND)
        rim = np.array(look["air"]) * 0.5
        if view.globe:
            common["uRim"] = rim * 0.8
            gl.Enable(CULL)
            gl.CullFace(FRONT)
            gl.FrontFace(CW)
            self.program("ball", True).use(**{**common, "uRim": rim}, uRadius=0.9985, uSea=look["sea"], uDeep=look["deep"],
                                           uGrid=float(look["grid"]))
            self.ball.draw()
            gl.Disable(CULL)
        self.program("tops", view.globe).use(**common)
        self.tops.draw()
        self.program("walls", view.globe).use(**common)
        self.walls.draw()
        gl.DepthMask(0)
        if look["border"][3] > 0:
            self.program("lines", view.globe).use(**common, uSize=(self.w, self.h), uLine=look["border"],
                                                  uWidth=float(look["border_width"]) * min(self.w, self.h) / 1080)
            self.lines.draw(TRIANGLES if self.lean else STRIP)
        if view.globe:
            gl.BlendFuncSeparate(0x0302, 1, 0, 1)
            gl.Enable(CULL)
            gl.CullFace(BACK)
            self.program("air", True).use(uVP=view.VP, uEye=view.eye, uRadius=1.09, uAir=look["air"], uAirAlpha=0.9)
            self.ball.draw()
            gl.Disable(CULL)
        gl.DepthMask(1)
        return self._finish(float(look["bloom"]))

    def _shadow_map(self, view, world):
        """Depth of the scene seen from the light, for the flat map."""
        reach = min(3.3, max(0.5, view.width * 1.6))
        middle = np.array([view.st["x"], view.st["y"], 0.0]) if reach < 3.3 else np.zeros(3)
        vp = orthographic(reach, 1, 30) @ look_at(middle + view.light * 12, middle, (0, 1, 0.001))
        if self.lean:
            lean.pick(view, self.h).select(vp, world, view.low, False, None, view.light)
        self.state.bind(0)
        self.flags.bind(1)
        self.no_shadow.bind(2)
        gl.BindFramebuffer(FRAMEBUFFER, self.shadow_fb)
        gl.Viewport(0, 0, SHADOW_SIZE, SHADOW_SIZE)
        gl.Clear(DEPTH_BIT)
        gl.Enable(OFFSET_FILL)
        gl.PolygonOffset(1.6, 3.0)
        for name, mesh in (("tops", self.tops), ("walls", self.walls)):
            self.program(name + " depth" if self.lean else name).use(
                uVP=vp, uGlobe=0.0, uLow=view.low, uState=0, uFlags=1, uShadow=2, uShadowOn=0.0)
            mesh.draw()
        gl.Disable(OFFSET_FILL)
        return vp

    def _finish(self, bloom):
        """Anti-aliased picture -> soft glow around bright parts -> 8-bit RGBA."""
        w, h = self.w, self.h
        gl.BindFramebuffer(READ_FB, self.main_fb)
        gl.BindFramebuffer(DRAW_FB, self.hdr_fb)
        gl.BlitFramebuffer(0, 0, w, h, 0, 0, w, h, COLOR_BIT, 0x2600)
        gl.Disable(DEPTH_TEST)
        gl.Disable(BLEND)
        b = self.blur
        for src, i, step, cut in ((self.hdr, 0, (3 / w, 0), 0.92), (b[0], 1, (0, 1 / b[0].h), 0.0),
                                  (b[1], 2, (1 / b[1].w, 0), 0.0), (b[2], 3, (0, 1 / b[2].h), 0.0)):
            gl.BindFramebuffer(FRAMEBUFFER, self.blur_fb[i])
            gl.Viewport(0, 0, b[i].w, b[i].h)
            src.bind(0)
            self.program("blur").use(uTex=0, uStep=step, uFrom=float(cut))
            self.quad.draw(STRIP)
        gl.BindFramebuffer(FRAMEBUFFER, self.out_fb)
        gl.Viewport(0, 0, w, h)
        self.hdr.bind(0)
        b[1].bind(1)
        b[3].bind(2)
        self.program("post").use(uTex=0, uNear=1, uFar=2, uBloom=bloom)
        self.quad.draw(STRIP)
        return read_pixels(self.out_fb, w, h)
