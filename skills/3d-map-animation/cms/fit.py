"""How many countries fit inside Australia, Africa or the Moon? The "fit" element and the maths behind it.

The countries go in one by one, smallest first. Each becomes a patch with its share of the area and its flag, until the
next one finds no room. The target is drawn on an equal-area map, and the patches are a power diagram (a Voronoi diagram
with weights) in which every cell has the size of its country. A board is worked out once and then kept in the cache.
"""
import csv
import functools
import hashlib
import json
import math
import os

import numpy as np
import skia

from . import geo, gfx, maps
from .data3d import country_set
from .elements import Element, register
from .elements3d import LINEAR, draw_flag
from .gfx import clamp01, draw_text, ease_in_out, ease_out, fill_paint, panel, smooth, stroke_paint, text_width
from .lite import cache_dir
from .scene import SpecError
from .styles import accent
from .world3d import countries, flag_image, has_flag

VERSION = 4        # goes up when boards must be worked out again
POINTS = 8000      # sample points per board, for the first guess
SMALLEST = 2e-4    # smallest patch as a share of the target, or Vatican City would be invisible
FLIGHT = 0.5       # seconds from the waiting line to the board
SIDES = ("south", "south east", "south west", "east", "west", "north")
SACRED = {"SA", "AF", "IQ", "IR", "BN"}  # flags with a religious text


@functools.lru_cache(maxsize=1)
def areas():
    """Total area in km2 per country code, from data/areas.csv."""
    with open(maps.DATA / "areas.csv", encoding="utf-8") as f:
        return {row["code"]: float(row["km2"]) for row in csv.DictReader(f)}


def area_of(i):
    m = countries().meta[i]
    return areas().get(m["code"], float(m["area"]))


# ---------------------------------------------------------------- the shape that gets filled
def _laea(xyz, basis):
    """Lambert's equal-area projection: unit vectors -> km, x to the right and y down."""
    v = xyz @ basis.T
    k = np.sqrt(2.0 / np.maximum(1.0 + v[:, 2], 1e-9)) * geo.R_EARTH
    return np.stack([k * v[:, 0], -k * v[:, 1]], 1)


def _ring_area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


class Target:
    """A name, an area in km2, and the outline: closed lines in km on an equal-area map."""

    def __init__(self, value):
        d = value if isinstance(value, dict) else {"countries": value}
        self.members = []
        if "countries" in d:
            try:
                self.members = country_set(d["countries"])
            except ValueError as e:
                raise SpecError(str(e))
            first = d["countries"] if isinstance(d["countries"], str) else ""
            names_ = [countries().meta[i]["name"] for i in self.members]
            label = first.split(":", 1)[-1] if ":" in first else names_[0] if len(names_) == 1 else \
                f"{', '.join(names_[:-1])} and {names_[-1]}" if len(names_) < 5 else f"{len(names_)} countries"
        elif "km2" not in d:
            raise SpecError("target needs a country, a list of countries or {\"name\": ..., \"km2\": ...}")
        else:
            label = "It"
        self.name = str(d.get("name", label))
        self.km2 = float(d.get("km2") or sum(area_of(i) for i in self.members))
        if self.km2 <= 0:
            raise SpecError("the target has no area")
        self.pieces = []  # per member: (index, its closed lines), for the flag that the target wears at first
        if self.members:
            self._map()
        else:  # the whole surface of a ball on an equal-area map is a disc
            r = math.sqrt(self.km2 / math.pi)
            a = np.linspace(0, 2 * math.pi, 361)[:-1]
            self.outline = [np.stack([r * np.cos(a), r * np.sin(a)], 1)]

    def _map(self):
        world = countries()
        rings = [[world.dir[s:s + n] for s, n, k in world.rings if k == i] for i in self.members]
        biggest = max((x for r in rings for x in r), key=len)
        lon, lat = (float(q) for q in geo.xyz2ll(biggest.mean(0) / np.linalg.norm(biggest.mean(0))))
        if abs(lat) > 75:  # Antarctica: the pole in the middle, Greenwich up
            lon, lat = 0.0, math.copysign(90.0, lat)
        basis = geo.basis(lon, lat)
        flat = [[_laea(x, basis) for x in r] for r in rings]
        union = skia.Simplify(geo.pack_path([x for r in flat for x in r], True))
        lines = [c[:-1] for c in geo.path_contours(union) if len(c) > 3]
        size = np.array([abs(_ring_area(c)) for c in lines])
        near = self._mainland(lines, size)
        self.outline = [self._turned(k, near, lines) for k in near]
        low, high = np.vstack(self.outline).min(0) - 1, np.vstack(self.outline).max(0) + 1
        for i, r in zip(self.members, flat):
            here = [x for x in r if (x.min(0) < high).all() and (x.max(0) > low).all()]
            if here:
                self.pieces.append((i, here))

    @staticmethod
    def _turned(k, near, lines):
        """Coasts run in one direction and the edges of holes (Lesotho in South Africa) in the other."""
        x, y = lines[k][0]
        depth = 0
        for j in near:
            if j != k:
                a, b = lines[j], np.roll(lines[j], -1, 0)
                cross = (a[:, 1] > y) != (b[:, 1] > y)
                a, b = a[cross], b[cross]
                depth += np.count_nonzero(x < (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1]) + a[:, 0]) % 2
        return lines[k] if (_ring_area(lines[k]) > 0) == (depth % 2 == 0) else lines[k][::-1]

    @staticmethod
    def _mainland(lines, size):
        """The outline that people know: the big parts and what lies near them. The bigger a part, the farther away it may
        be: Tasmania, Sardinia and Alaska stay, Hawaii, Okinawa and French Guiana go."""
        share, side = size / size.sum(), math.sqrt(size.sum())
        order = [k for k in np.argsort(-size) if share[k] > 1e-5]
        dots = {k: lines[k][:: max(1, len(lines[k]) // 150)] for k in order}
        big = [k for k in order if share[k] > 0.015]

        def near(k, others):
            gap = min(np.hypot(*(dots[k][:, None] - dots[j][None]).reshape(-1, 2).T).min() for j in others)
            return gap < side * min(0.15 + 25 * share[k], 0.35 + 3 * share[k])

        kept, new = [], order[:1]
        while new:
            kept += new
            new = [k for k in big if k not in kept and near(k, kept)]
        return kept + [k for k in order if k not in big and k not in kept and near(k, kept)]


# ---------------------------------------------------------------- patches
def _inside(path, low, high, step):
    """Points of a square grid that lie inside a path."""
    w, h = (int(math.ceil(q / step)) for q in high - low)
    surface = skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(w, h))
    c = surface.getCanvas()
    c.clear(skia.ColorBLACK)
    c.scale(1 / step, 1 / step)
    c.translate(-float(low[0]), -float(low[1]))
    c.drawPath(path, skia.Paint(Color=skia.ColorWHITE, AntiAlias=False))
    row, col = np.nonzero(surface.toarray()[:, :, 0] > 127)
    return np.stack([low[0] + (col + 0.5) * step, low[1] + (row + 0.5) * step], 1)


def _places(p, share, want):
    """First places: from the start on, each country takes the free land around the free point that is nearest."""
    far, free, sites = np.hypot(*p.T), np.ones(len(p), bool), np.empty((len(want), 2))
    owed = 0.0
    for i, size in enumerate(want):
        left = np.flatnonzero(free)
        if not len(left):
            sites[i] = p[np.argmax(far)] + 1e-3 * i
            continue
        q = p[left]
        d = np.hypot(*(q - q[np.argmin(far[left])]).T)
        near = np.argsort(d)
        total = np.cumsum(share[left[near]])
        k = max(1, int(np.searchsorted(total, size - owed)) + 1)
        mine = left[near[:k]]
        owed += float(share[mine].sum()) - size
        sites[i] = np.average(p[mine], axis=0, weights=share[mine])
        free[mine] = False
    return sites


def _settle(p, share, sites, want):
    """Round cells with roughly the right areas, from sample points. The borders are soft at first, so that every cell
    always has a part of the area, and become sharper in every round (optimal transport with a falling temperature)."""
    w = want / math.pi
    every = p, share, (p * p).sum(1)[:, None]
    rough = p[::3], share[::3] / share[::3].sum(), every[2][::3]  # enough as long as the borders are soft

    def cells(w):
        e = (w - square - (sites * sites).sum(1) + 2 * p @ sites.T) / heat
        top = e.max(1, keepdims=True)
        part = np.exp(e - top)
        total = part.sum(1, keepdims=True)
        return part / total, float(w @ want) - heat * float(share @ (top + np.log(total))[:, 0])

    def balance(w):
        part, value = cells(w)
        for _ in range(12):
            size = np.maximum(share @ part, 1e-12)
            if (np.abs(size - want) < 0.05 * want).all():
                return w, part, True
            slope = np.diag(size) - part.T @ (part * share[:, None])
            newton = np.linalg.solve(slope + np.diag(1e-3 * want), want - size)
            for step in (newton, 0.3 * newton, 0.1 * newton, np.clip(newton, -20, 20), np.clip(newton, -3, 3),
                         np.log(want / size)):  # the last one always leads uphill
                new, higher = cells(w + heat * step)
                if higher > value + 1e-4 * heat * float(step @ (want - size)):
                    break
            w, part, value = w + heat * step, new, higher
        return w, part, False

    # cool down, find round shapes, then cool down further with the sites at rest
    # (it starts so warm that land on both sides of a sea still exchanges area)
    last, tries = 0.3, 0
    plan = [(0.1, 0), (0.03, 0), (0.01, 0), (4e-3, 0), (1.6e-3, 0), (7e-4, 1), (7e-4, 1), (2.5e-4, 1), *[(1e-4, 1)] * 5,
            *[(4e-5, 1)] * 3, (2e-5, 0), (1e-5, 0)]
    while plan:
        heat, moves = plan[0]
        p, share, square = rough if heat > 2e-4 else every
        new, part, good = balance(w)
        if not good and heat < 0.8 * last:  # too cold at once: go there in smaller steps
            if tries == 12:  # it does not work from this side (246 of 247 targets need 9 or less)
                return sites, None
            plan.insert(0, (math.sqrt(heat * last), 0))
            tries += 1
            continue
        plan.pop(0)
        w, last = new, heat
        if moves:  # towards the middle of the own cell, as soon as the cell has a shape
            size = np.maximum(share @ part, 1e-9)
            middle = part.T @ (p * share[:, None]) / size[:, None]
            way = 0.7 * np.clip(want / (12 * heat), 0, 1)
            w = w - (1 - (1 - way) ** 2) * ((middle - sites) ** 2).sum(1)  # its own land is as far away as before
            sites = sites + way[:, None] * (middle - sites)
    return sites, w


def _polygon(i, sites, weights, reach):
    """The cell of site i: the corners of a convex polygon, and per edge the site on its other side (-1 for none)."""
    x, y = sites[i]
    poly = [(x - reach, y - reach, -1), (x + reach, y - reach, -1), (x + reach, y + reach, -1), (x - reach, y + reach, -1)]
    d = sites - sites[i]
    dist = np.hypot(*d.T)
    dist[i] = 1.0
    line = (dist ** 2 + weights[i] - weights) / (2 * dist)  # distance from the site to the border with each other site
    line[i] = np.inf
    far = 3.0 * reach
    for j in np.argsort(line):
        if line[j] >= far:
            break
        a, b = d[j] / dist[j]
        side = [a * (px - x) + b * (py - y) - line[j] for px, py, _ in poly]
        cut = []
        for k, ((px, py, edge), s) in enumerate(zip(poly, side)):
            (qx, qy, _), r = poly[(k + 1) % len(poly)], side[(k + 1) % len(poly)]
            if s <= 0:
                cut.append((px, py, edge))
            if (s <= 0) != (r <= 0):
                f = s / (s - r)
                cut.append((px + (qx - px) * f, py + (qy - py) * f, int(j) if s <= 0 else edge))
        poly = cut
        if len(poly) < 3:
            return None, None
        far = max(math.hypot(px - x, py - y) for px, py, _ in poly)
    return np.array([q[:2] for q in poly]), [q[2] for q in poly]


def _clip(line, poly):
    """The part of a closed line's inside that lies in a convex polygon (Sutherland and Hodgman), or None.
    The corners of the polygon run in the direction in which _ring_area is positive."""
    if (line.max(0) < poly.min(0)).any() or (line.min(0) > poly.max(0)).any():
        return None
    for a, b in zip(poly, np.roll(poly, -1, 0)):
        side = (b[0] - a[0]) * (line[:, 1] - a[1]) - (b[1] - a[1]) * (line[:, 0] - a[0])
        inside = side >= 0
        if inside.all():
            continue
        if not inside.any():
            return None
        after, side2 = np.roll(line, -1, 0), np.roll(side, -1)
        crossing = inside != (side2 >= 0)
        both = np.stack([line, line], 1)
        both[crossing, 1] += (after - line)[crossing] * (side / np.where(crossing, side - side2, 1))[crossing, None]
        line = both.reshape(-1, 2)[np.stack([inside, crossing], 1).ravel()]
    return line if len(line) > 2 else None


def _pieces(lines, poly):
    """What _clip finds for these lines together, with every part as a closed line of its own, or None. _clip joins the
    parts on both sides of a bay by a line along the border of the polygon. It has no area, but its stroke is seen."""
    lines = [q for q in lines if (q.max(0) >= poly.min(0)).all() and (q.min(0) <= poly.max(0)).all()]
    near = 1e-6 * float(np.ptp(poly, 0).max())
    for a, b in zip(poly, np.roll(poly, -1, 0)):
        way = (b - a) / max(np.hypot(*(b - a)), 1e-12)
        closed, runs = [], []
        for q in lines:
            side = way[0] * (q[:, 1] - a[1]) - way[1] * (q[:, 0] - a[0])
            inside = side >= 0
            if inside.all():
                closed.append(q)
            if inside.all() or not inside.any():
                continue
            first = int(np.argmin(inside))  # begin outside, then every run inside is in one piece
            q, side, inside = (np.r_[x[first:], x[:first], x[first:first + 1]] for x in (q, side, inside))
            change = np.flatnonzero(inside[1:] != inside[:-1])
            cross = q[change] + (q[change + 1] - q[change]) * (side[change] / (side[change] - side[change + 1]))[:, None]
            runs += [np.vstack([cross[k], q[change[k] + 1:change[k + 1] + 1], cross[k + 1]]) for k in range(0, len(change), 2)]
        # along the border, the first run that leaves the polygon goes on with the first one that enters it, and so on
        enter, leave = (np.array([(r[k] - a) @ way for r in runs]) for k in (0, -1))
        first, last = np.argsort(enter, kind="stable"), np.argsort(leave, kind="stable")
        if (enter[first] < leave[last] - near).any() or (leave[last][1:] < enter[first][:-1] - near).any():
            return None
        after = dict(zip(last.tolist(), first.tolist()))
        while after:
            k, ring = next(iter(after)), []
            while k in after:
                ring.append(runs[k])
                k = after.pop(k)
            closed.append(np.vstack(ring))
        lines = closed
    return [q for q in lines if len(q) > 2 and abs(_ring_area(q)) > near * near]


def _cut(outline, sites, weights):
    """Cut the outline into the cells -> lines per cell, area per cell, how the areas react to the weights, and the
    sum over the area of (distance to the site)^2 - weight."""
    n, reach = len(sites), 2.0 * float(np.ptp(np.vstack(outline), 0).max())
    lines, size, react, spread = [[] for _ in range(n)], np.zeros(n), np.zeros((n, n)), 0.0
    for i in range(n):
        poly, edges = _polygon(i, sites, weights, reach)
        for c in outline if poly is not None else []:
            part = _clip(c, poly)
            if part is None:
                continue
            lines[i].append(part)
            size[i] += _ring_area(part)
            (px, py), (qx, qy) = (part - sites[i]).T, (np.roll(part, -1, 0) - sites[i]).T
            spread += float(((px * qy - qx * py) * (px * px + px * qx + qx * qx + py * py + py * qy + qy * qy)).sum()) / 12
            step = np.roll(part, -1, 0) - part
            for a, b, j in zip(poly, np.roll(poly, -1, 0), edges):
                if j < 0:
                    continue
                way = (b - a) / max(np.hypot(*(b - a)), 1e-12)
                off = np.abs((part - a) @ [-way[1], way[0]])
                on = (off < 1e-6 * reach) & (np.roll(off, -1) < 1e-6 * reach)
                react[i, j] -= max(0.0, float((step[on] @ way).sum())) / (2 * np.hypot(*(sites[j] - sites[i])))
    react = (react + react.T) / 2
    react[np.diag_indices(n)] = -react.sum(1)
    return lines, size, react, spread - float(size @ weights)


def _alone(outline, sites, w, want, i, reach):
    """The weight with which cell i has its area while all the others keep their weights (its area grows with it)."""
    w = w.copy()

    def miss(x):
        w[i] = x
        poly = _polygon(i, sites, w, reach)[0]
        return sum(_ring_area(q) for q in (_clip(c, poly) for c in outline) if q is not None) - want[i] if poly is not None else -want[i]

    a, fa, step = w[i], miss(w[i]), want[i]
    b, fb = a, fa
    for _ in range(40):  # find the two sides
        if (fa > 0) != (fb > 0):
            break
        a, fa, b = b, fb, b + (step if fb < 0 else -step)
        fb, step = miss(b), 2 * step
    for _ in range(40):
        if abs(fb) < 1e-3 * want[i]:
            break
        c = (a + b) / 2
        fc = miss(c)
        a, fa, b, fb = (b, fb, c, fc) if (fc > 0) != (fb > 0) else (a, fa, c, fc)
    return b


def _balance(outline, sites, w, want):
    """The weights with which every cell gets exactly its area. They are the top of a concave function (its slope is
    want - size), so Newton's steps arrive when each stops at the highest point of its line."""
    now, most, reach = _cut(outline, sites, w), want.mean(), 2.0 * float(np.ptp(np.vstack(outline), 0).max())
    for k in range(60):
        size, react = now[1:3]
        if (np.abs(size - want) < 0.002 * want).all():
            break
        if k % 6 == 5:  # cells on islands of their own: bring each to its area by itself, that leads uphill too
            w = w.copy()
            for i in np.argsort(-np.abs(size - want) / want):
                if abs(size[i] - want[i]) > 0.02 * want[i]:
                    w[i] = _alone(outline, sites, w, want, i, reach)
            now, most = _cut(outline, sites, w), want.mean()
            continue
        react = react + np.diag(np.maximum(0.0, 0.3 - np.diag(react)))
        for damp in 10.0 ** np.arange(-6, 7):  # islands without a land border to the others would jump far without it
            step = np.linalg.solve(react + damp * np.eye(len(w)), want - size)
            if np.abs(step).max() <= most:
                break
        slope, low, high, best, far = float(step @ (want - size)), 0.0, None, None, 1.0
        for _ in range(8):  # along this line the slope falls: go to where it is almost flat
            new = _cut(outline, sites, w + far * step)
            here = float(step @ (want - new[1]))
            if here >= -0.1 * slope:
                low, best = far, new
                if far == 1.0 or here < 0.5 * slope:
                    break
            else:
                high = far
            far = (low + high) / 2 if low else high / 4
        if best is None:
            break
        most = 3 * most if low == 1.0 else max(1.5 * low * np.abs(step).max(), 1e-3 * want.min())
        w, now = w + low * step, best
    cells = []
    for i, (own, size) in enumerate(zip(now[0], now[1])):
        parts = _pieces(outline, _polygon(i, sites, w, reach)[0]) if own else None
        good = parts and abs(sum(_ring_area(q) for q in parts) - size) < 1e-5 * size
        cells.append(parts if good else own)
    return cells, np.abs(now[1] - want) / want


def _cells(outline, shares, start):
    """Cut the inside of the outline into cells with these shares of its area, the first ones close to the start."""
    path = geo.pack_path(outline, True, 1)
    low, high = np.vstack(outline).min(0), np.vstack(outline).max(0)
    km2 = sum(_ring_area(c) for c in outline)
    points = _inside(path, low, high, math.sqrt(km2 / POINTS))
    # the first countries are tiny, so the area where they go gets finer points
    far = np.hypot(*(points - start).T)
    first = min(0.25, float(np.cumsum(shares)[int(len(shares) * 0.6)]) * 1.3)
    reach = np.quantile(far, first)
    fine = _inside(path, np.maximum(low, start - reach), np.minimum(high, start + reach), math.sqrt(1.3 * first * km2 / POINTS))
    fine = fine[np.hypot(*(fine - start).T) < reach]
    rest = points[far >= reach]
    share = np.r_[np.full(len(fine), (far < reach).mean() / max(len(fine), 1)), np.full(len(rest), 1 / len(points))]
    p = (np.vstack([fine, rest]) - start) / math.sqrt(km2)
    sites, w = _settle(p, share, _places(p, share, shares), shares)
    if w is None:
        return [[] for _ in shares], np.ones(len(shares))
    return _balance(outline, sites * math.sqrt(km2) + start, w * km2, shares * km2)


class Board:
    """The target with a patch for every country that fits."""

    def __init__(self, target, order, start):
        self.target = target
        self.fits, self.filled = count(target, order)
        km2 = np.array([area_of(i) for i in order])
        self.order = list(order[:self.fits])
        self.next = order[self.fits] if self.fits < len(order) else None  # the first one without room
        self.low, self.high = np.vstack(target.outline).min(0), np.vstack(target.outline).max(0)
        self.side = self._fill(km2[:self.fits] / target.km2, str(start))

    def _fill(self, share, wanted):
        """Work out the patches. Countries in several parts (Malaysia) do not come out right from every side."""
        best = None
        for side in dict.fromkeys([wanted, *SIDES]):
            self.start = self._start(side)
            self._patches(share)
            if self.error.max() < 0.01:
                return side
            if best is None or self.error.max() < best[0]:
                best = self.error.max(), side
        if best[0] >= 1:
            raise SpecError(f"found no patches for {self.target.name} with these countries. Try another \"order\" or fewer countries")
        self.start = self._start(best[1])
        self._patches(share)
        return best[1]

    def _start(self, side):
        """The corner from which the target fills up."""
        points = np.vstack([c for c in self.target.outline if abs(_ring_area(c)) > 2e-3 * self.target.km2])
        ways = {"south": (0.0, 1.0), "north": (0.0, -1.0), "east": (1.0, 0.0), "west": (-1.0, 0.0)}
        way = np.zeros(2)
        for word in str(side).lower().replace("-", " ").split():
            if word not in ways:
                raise SpecError("\"from\" must be south, north, east, west or two of them, such as \"south west\"")
            way += ways[word]
        return points[np.argmax(points @ way)]

    def _patches(self, share):
        free = max(0.0, 1.0 - share.sum())
        shown = np.maximum(share, SMALLEST)
        self.enlarged = int((share < SMALLEST).sum())
        shown *= (1 - free) / shown.sum()
        parts = max(1, math.ceil(free / max(0.6 * shown[-1], 0.004))) if free > 1e-4 else 0
        everything = np.r_[shown, np.full(parts, free / max(parts, 1))]
        key = json.dumps([VERSION, POINTS, SMALLEST, [round(float(s), 9) for s in everything],
                          [[len(c), *np.round(c[:: max(1, len(c) // 9)], 1).ravel().tolist()] for c in self.target.outline],
                          np.round(self.start, 1).tolist()])
        file = cache_dir() / f"fit-{hashlib.sha1(key.encode()).hexdigest()[:20]}.npz"
        if not file.exists():
            print(f"working out {self.fits} patches for {self.target.name} (only the first time)", flush=True)
            cells, error = _cells(self.target.outline, everything, self.start)
            lines = [x for own in cells for x in own]
            owner = [i for i, own in enumerate(cells) for _ in own]
            part = file.with_name(f"{file.stem}-{os.getpid()}.npz")
            np.savez(part, points=np.vstack([np.zeros((0, 2)), *lines]).astype(np.float32), length=[len(x) for x in lines], owner=owner, error=error)
            os.replace(part, file)
        z = np.load(file)
        self.error = z["error"][:self.fits]
        lines, owner = np.split(z["points"], np.cumsum(z["length"])[:-1]), z["owner"]
        self.lines = [[x for x, o in zip(lines, owner) if o == i] for i in range(len(everything))]
        self.box = np.zeros((len(everything), 4))
        self.middle = np.zeros((len(everything), 2))
        for i, own in enumerate(self.lines):
            if own:
                best = max(own, key=lambda x: abs(_ring_area(x)))
                self.box[i] = *best.min(0), *best.max(0)
                self.middle[i] = self._middle(best)
            else:
                self.box[i], self.middle[i] = np.tile(self.start, 2), self.start
        self.size = np.sqrt(everything * self.target.km2)
        self.gap = self.middle[self.fits + int(np.argmax([sum(abs(_ring_area(x)) for x in own)
                                                          for own in self.lines[self.fits:]]))] if parts else self.start

    @staticmethod
    def _middle(p):
        q = np.roll(p, -1, 0)
        cross = p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]
        return ((p + q) * cross[:, None]).sum(0) / (3 * cross.sum()) if abs(cross.sum()) > 1e-6 else p.mean(0)


def queue(target, which="all", order="smallest"):
    """The countries that want to go in, in their order. A country does not go into itself."""
    if isinstance(which, str) and "," in which:
        which = [x.strip() for x in which.split(",")]
    try:
        out = [i for i in country_set(which) if i not in target.members or len(target.members) > 1]
    except ValueError as e:
        raise SpecError(str(e))
    if order in ("smallest", "biggest"):
        out.sort(key=area_of, reverse=order == "biggest")
    elif order != "list":
        raise SpecError("order must be smallest, biggest or list")
    if not out:
        raise SpecError("no countries to put in")
    return out


def count(target, order):
    """How many of them fit, and how full the target is after each one (as a share of its area)."""
    total = np.cumsum([area_of(i) for i in order])
    n = int(np.searchsorted(total, target.km2 * (1 + 1e-12), side="right"))
    if not n:
        raise SpecError(f"not one of the countries fits inside {target.name}")
    return n, np.r_[0.0, total[:n]] / target.km2


def facts(target, order):
    """What a script may say about it, as lines of text."""
    n, full = count(target, order)
    name = lambda i: countries().meta[i]["name"]
    out = [f"{n} of {len(order)} countries fit inside {target.name} ({target.km2:,.0f} km2). It is then {full[-1]:.1%} full."]
    if n < len(order):
        i = order[n]
        over = area_of(i) - (1 - full[-1]) * target.km2
        out.append(f"No room for the next one: {name(i)} ({area_of(i):,.0f} km2, {over:,.0f} km2 too much).")
    steps = [k for k in (5, 10, 25, 50, 75, 100, 125, 150) if k < n]
    if steps:
        out.append("How full: " + ", ".join(f"{full[k] * 100:.{1 if full[k] >= 0.001 else 3}f}% after {k}" for k in steps)
                   + f". Half full after {int(np.searchsorted(full, 0.5))}.")
    return out


# ---------------------------------------------------------------- the element
LOOK = {"land": "#f6ecd6", "side": "#b98d4f", "edge": "#0b1335", "bar": "#070b1e", "stamp": "#e3262e"}


@register("fit", "ui")
class Fit(Element):
    """Fill a country, a continent or any area with countries, smallest first, until the next one has no room."""
    kinds = ("plain", "globe", "flat", "3d")
    required = ("target",)
    defaults = {"countries": "all", "order": "smallest", "from": "south", "fill": None, "reject": None, "cover": 0.7, "zoom": 8.0,
                "clear": None, "pull": None, "note": None, "x": None, "y": None, "width": None, "height": None, "count": True, "count_y": None,
                "line": True, "line_y": None, "labels": True, "of": True}
    fade_in = 0.0
    fade_out = 0.0

    def words(self):
        return 4

    def setup(self):
        d, W, H = self.d, self.spec.W, self.spec.H
        tall = H > W
        self.unit = min(W, H) / 1080
        preset = dict(x=W / 2, y=0.437 * H, width=0.95 * W, height=0.355 * H, count_y=0.226 * H, line_y=0.7 * H) if tall else \
            dict(x=0.66 * W, y=0.49 * H, width=0.6 * W, height=0.84 * H, count_y=0.49 * H, line_y=0.87 * H)
        self.at = {k: float(d[k] if d[k] is not None else v) for k, v in preset.items()}
        self.tall = tall
        target = Target(d["target"])
        order = queue(target, d["countries"], d["order"])
        self.everyone, self.facts = len(order), facts(target, order)
        self.board = b = Board(target, order, d["from"])
        self.schedule()
        self.cover_end = self.moment(d["cover"]) if d["cover"] else self.t0
        self.clear = math.inf if d["clear"] is None else self.spec.duration - 0.6 if d["clear"] == "end" else self.moment(d["clear"])
        self._draw = None  # paths and paints, made by the first frame of each process
        self.camera_path()
        self.names = [countries().meta[i]["name"] for i in b.order]

    def report(self):
        """For "check"."""
        b = self.board
        small = f", only the {b.enlarged} smallest are enlarged until they can be seen" if b.enlarged else ""
        off = int(np.argmax(b.error))
        out = [*self.facts, f"Every patch has the true share of the area{small}." if b.error[off] < 0.01 else
               f"The patch of {self.names[off]} is {b.error[off]:.0%} off its true area, from every side."]
        if b.side != str(self.d["from"]):
            out.append(f"The filling starts in the {b.side}: from the {self.d['from']} the patches do not get their true areas.")
        return out

    def schedule(self):
        """When every country lands."""
        n, fill = self.board.fits, self.d["fill"]
        if fill is None:
            a, b = self.t0 + 1.4, max(self.t0 + 2.4, min(self.t1, self.spec.duration) - 3.4)
            share = [0, 0.06, 0.5, 0.9, 1] if n > 12 else [0, 1]
            pairs = [(a + (b - a) * u, n * s) for u, s in zip([0, 0.24, 0.62, 0.88, 1] if n > 12 else [0, 1], share)]
        else:
            if not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in fill):
                raise SpecError("fill must be a list of [time, count] pairs")
            pairs = [(self.moment(at), n if count == "all" else min(float(count), n)) for at, count in fill]
            if pairs[0][1] > 0:
                pairs.insert(0, (pairs[0][0] - 0.05, 0.0))
        self.when, self.counts = [np.array(x, float) for x in zip(*pairs)]
        if (np.diff(self.when) < 0).any() or (np.diff(self.counts) < 0).any():
            raise SpecError("the times and the counts in fill must go up")
        if self.counts[-1] < n and self.d["reject"] is not None:
            raise SpecError(f"{n} countries fit, but fill stops at {self.counts[-1]:g}. Write \"all\" as the last count")
        self.shown = int(self.counts[-1])
        steps = np.arange(1, self.shown + 1)
        self.lands = np.interp(steps, self.counts + np.arange(len(self.counts)) * 1e-9, self.when)
        self.leaves = self.lands - FLIGHT
        done = self.lands[-1] if len(self.lands) else self.t0
        full = self.shown == n and self.board.next is not None and self.d["reject"] is not False
        self.reject = (self.moment(self.d["reject"]) if self.d["reject"] not in (None, True) else done + 0.9) if full else None

    def camera_path(self):
        """Close to the first tiny countries, then further and further away."""
        b, w, h = self.board, self.at["width"], self.at["height"]
        whole = np.array([*b.low, *b.high])
        t = np.arange(self.t0 - 1, self.t1 + 1, 1 / 60)
        count = np.interp(t + 0.3, self.when, self.counts)
        size = (whole[2:] - whole[:2])
        base = min(w / size[0], h / size[1])
        top = base * max(1.0, float(self.d["zoom"]))
        low = np.minimum.accumulate(np.vstack([b.box[:1, :2], b.box[:self.shown, :2]]))
        high = np.maximum.accumulate(np.vstack([b.box[:1, 2:], b.box[:self.shown, 2:]]))
        k = np.clip(count, 0, self.shown)
        i = np.minimum(k.astype(int), max(self.shown - 1, 0))
        f = (k - i)[:, None]
        lo, hi = (q[i] * (1 - f) + q[np.minimum(i + 1, len(q) - 1)] * f for q in (low, high))
        bell = np.exp(-np.linspace(-2.6, 2.6, 61) ** 2 / 2)
        soft = lambda q: np.convolve(np.pad(q, 30, mode="edge"), bell / bell.sum(), "valid")
        middle, reach = np.stack([soft(q) for q in ((lo + hi) / 2).T], 1), (hi - lo) * 1.7
        want = np.minimum(w / np.maximum(reach[:, 0], 1e-6), h / np.maximum(reach[:, 1], 1e-6))
        want = np.exp(soft(np.log(np.clip(want, base, top))))
        away = (count <= 0) | (count >= self.shown)
        scale = soft(np.log(np.where(away, base, want)))
        if self.d["pull"] is not None:
            back = np.array([smooth(q) for q in (t - self.moment(self.d["pull"])) / 1.3])
            scale = scale * (1 - back) + math.log(base) * back
        scale = np.exp(scale)
        near = np.clip((1 / base - 1 / scale) / np.maximum(1 / base - 1 / want, 1e-9), 0, 1)
        near *= np.array([smooth(q) for q in np.log(want / base) / math.log(1.8)])
        middle = middle * near[:, None] + (whole[:2] + whole[2:]) / 2 * (1 - near[:, None])
        self.cam = t, middle[:, 0], middle[:, 1], scale

    # ------------------------------------------------------------ drawing
    def prepare(self, st):
        b, out = self.board, type("Drawing", (), {})()
        out.look = {**LOOK, **st.get("fit", {})}
        speck = 90 * (self.unit / self.cam[3].min()) ** 2  # islands of a few pixels would only be black dots
        out.whole = geo.pack_path([q for q in b.target.outline if abs(_ring_area(q)) > speck], True, 1)
        out.cells, out.loose = [], []
        for i, lines in zip(b.order, b.lines):
            size = [abs(_ring_area(q)) for q in lines]
            big = [q for q, a in zip(lines, size) if a > min(speck, 0.2 * max(size))]
            out.cells.append((geo.pack_path(lines, True), self.flag_paint(i, np.vstack(lines) if lines else np.zeros((1, 2)))))
            out.loose.append(geo.pack_path(big, True) if big else out.cells[-1][0])
        out.cover = [(geo.pack_path(lines, True), self.flag_paint(i, max(lines, key=len))) for i, lines in b.target.pieces]
        return out

    @staticmethod
    def flag_paint(i, points):
        """Fill a shape with a flag, not stretched too much."""
        code = countries().meta[i]["code"]
        if not has_flag(code):
            return fill_paint("#ffffff" if code == "AQ" else tuple(float(x) for x in countries().wall[i]))
        low, high = points.min(0), points.max(0)
        w, h = np.maximum(high - low, 1e-3)
        shape = min(1.9, max(1.05, w / h))
        fw = max(w, h * shape)
        fh, x, y, image = fw / shape, (low[0] + high[0] - fw) / 2, (low[1] + high[1]) / 2, flag_image(code)
        m = skia.Matrix()
        m.setAll(fw / image.width(), 0, x, 0, fh / image.height(), y - fh / 2, 0, 0, 1)
        paint = skia.Paint(AntiAlias=True)
        paint.setShader(image.makeShader(skia.TileMode.kClamp, skia.TileMode.kClamp, LINEAR, m))
        return paint

    def view(self, t):
        g, x, y, z = self.cam
        return float(np.interp(t, g, x)), float(np.interp(t, g, y)), float(np.interp(t, g, z))

    def draw(self, ctx, t, a):
        if self._draw is None:
            self._draw = self.prepare(ctx.st)
        c, out = ctx.c, self._draw
        if a < 0.999:
            c.saveLayerAlpha(None, int(255 * a))
        vx, vy, z = self.view(t)
        shake = 0.0
        if self.reject and t >= self.reject:
            shake = 14 * self.unit * math.exp(-(t - self.reject) * 8) * math.sin((t - self.reject) * 70)
        close = z > self.cam[3][0] * 1.01  # then the board is bigger than its place
        if close:
            c.saveLayer(None, None)
        c.save()
        c.translate(self.at["x"] + shake, self.at["y"])
        c.scale(z, z)
        c.translate(-vx, -vy)
        self.slab(c, out, z)
        self.patches(c, out, t, z)
        c.restore()
        if close:
            c.drawPaint(self.window())
            c.restore()
        place = lambda p: (self.at["x"] + shake + (p[0] - vx) * z, self.at["y"] + (p[1] - vy) * z)
        if self.d["line"]:
            self.waiting(ctx, t)
        self.flying(ctx, t, z, place)
        if self.d["count"]:
            self.counter(ctx, t)
        if self.d["labels"]:
            self.label(ctx, t)
        if a < 0.999:
            c.restore()

    def texts(self, ctx, t, a):
        """Only the texts, for "check": they must not lie on others."""
        if self._draw is None:
            self._draw = self.prepare(ctx.st)
        for wanted, part in (("line", self.waiting), ("count", self.counter), ("labels", self.label)):
            if self.d[wanted]:
                part(ctx, t)

    @functools.cached_property
    def _window(self):
        soft, end = 90 * self.unit, (0, self.spec.H) if self.tall else (self.spec.W, 0)
        if self.tall:
            top, low = self.at["count_y"] + 62 * self.unit, self.at["line_y"] - 20 * self.unit
            stops, seen = [0, top, top + soft, low, low + soft, end[1]], (0, 0, 255, 255, 0, 0)
        else:  # the texts stand on the left
            side = self.at["x"] - self.at["width"] / 2 - soft
            stops, seen = [0, side, side + soft, end[0]], (0, 0, 255, 255)
        shade = skia.GradientShader.MakeLinear([skia.Point(0, 0), skia.Point(*end)], [skia.Color(0, 0, 0, a) for a in seen],
                                               [q / max(end) for q in stops])
        paint = skia.Paint()
        paint.setShader(shade)
        paint.setBlendMode(skia.BlendMode.kDstIn)
        return paint

    def window(self):
        """Fades the board out behind the counter and the waiting line."""
        return self._window

    def slab(self, c, out, z):
        """The empty target as a thick board."""
        px = self.unit / z
        c.save()
        c.translate(0, 34 * px)
        c.drawPath(out.whole, fill_paint("#000000", 0.4, blur=26 * px))
        c.restore()
        for k in range(9, 0, -1):
            c.save()
            c.translate(0, 2.4 * k * px)
            c.drawPath(out.whole, fill_paint(gfx.mix(out.look["side"], "#3d2a12", k / 14)))
            c.restore()
        c.drawPath(out.whole, fill_paint(out.look["land"]))

    def patches(self, c, out, t, z):
        px = self.unit / z
        edge = stroke_paint(out.look["edge"], 3.0 * px)
        gone = clamp01((t - self.clear) / 0.35)
        age = t - self.lands
        still = np.flatnonzero((age >= 0.42) & (t < self.clear))
        c.save()
        c.clipPath(out.whole, skia.ClipOp.kIntersect, True)
        for i in still:
            c.drawPath(*out.cells[i])
        for i in still:
            c.drawPath(out.cells[i][0], edge)
        c.restore()
        worn = 0.0
        if self.d["cover"]:
            worn = 1 - smooth((t - self.cover_end) / 0.35) if t < self.cover_end + 0.35 else smooth((t - self.clear - 0.3) / 0.25)
        if worn > 0:
            for path, paint in out.cover:
                paint.setAlphaf(float(worn))
                c.drawPath(path, paint)
                if len(out.cover) > 1:
                    c.drawPath(path, stroke_paint(out.look["edge"], 2.2 * px, worn))
        c.drawPath(out.whole, stroke_paint(out.look["edge"], 5.0 * px))
        moving = np.flatnonzero((age >= 0) & (age < 0.42)) if t < self.clear else np.flatnonzero(age >= 0) if gone < 1 else []
        for i in moving:
            x, y = self.board.middle[i]
            if t < self.clear:
                u = float(age[i])
                s = 1 + 0.42 * math.exp(-9 * u) * math.cos(13 * u)
            else:
                s = 1 - ease_in_out(clamp01(gone * 1.5 - 0.5 * i / max(self.shown, 1)))
            if s <= 0.01:
                continue
            path, paint = out.loose[i], out.cells[i][1]
            c.save()
            c.translate(float(x), float(y))
            c.scale(s, s)
            c.translate(-float(x), -float(y))
            c.save()
            c.translate(0, 9 * px)
            c.drawPath(path, fill_paint("#000000", 0.35, blur=7 * px))
            c.restore()
            c.drawPath(path, paint)
            if t < self.clear:
                c.drawPath(path, fill_paint("#ffffff", 0.75 * math.exp(-9 * age[i])))
            c.drawPath(path, edge)
            c.restore()

    def head(self):
        """Where the next country waits."""
        return (self.at["x"] - 0.36 * self.spec.W, self.at["line_y"]) if self.tall else (0.09 * self.spec.W, self.at["line_y"])

    def waiting(self, ctx, t):
        """The countries that still wait, in a line that moves up."""
        c, b, u = ctx.c, self.board, self.unit
        left = b.order[self.shown:] if self.shown < b.fits else []
        queue = [*b.order[:self.shown], *left, *([b.next] if b.next is not None else [])]
        ends = self.reject if self.reject else (self.lands[-1] if len(self.lands) else self.t0) + 0.3
        a = 1 - smooth((t - ends + 0.35) / 0.3)
        if a <= 0.01:
            return
        x, y = self.head()
        w, step = 104 * u, 122 * u
        width = (0.8 if self.tall else 0.27) * self.spec.W
        panel(c, x - 0.75 * w, y - 0.5 * w, width, w, 0.26 * w, ctx.st["panel"], a * 0.66, shadow=0.35)
        gone = float(np.interp(t, self.leaves + 0.03, np.arange(1, self.shown + 1), left=0.0)) if self.shown else 0.0
        if self.shown and t < self.leaves[0]:
            gone = 0.0
        room = int(width / step) + 1
        c.save()
        c.clipRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(x - 0.75 * w, y - 0.5 * w, width, w), 0.26 * w, 0.26 * w), True)
        for k in range(int(gone), min(len(queue), int(gone) + room + 1)):
            code = countries().meta[queue[k]]["code"]
            at = x + (k - gone) * step
            fade = a * clamp01((x - 0.75 * w + width - at - 0.2 * w) / (0.6 * w)) * clamp01(1 + (k - gone))
            if fade > 0.01 and has_flag(code):
                draw_flag(c, code, at - w / 2 + 6 * u, y - w * 0.28, w * 0.84, fade)
        c.restore()
        waits, size = self.everyone - int(np.count_nonzero(self.leaves <= t)), (34 if self.tall else 27) * u
        below = dict(halo=ctx.st["halo"], halo_w=6 * u)
        draw_text(c, f"{waits} waiting", x - 0.75 * w + width, y + 0.5 * w + 1.3 * size, "black", size, ctx.st["text_dim"], a, align="right", **below)
        if self.d["note"]:
            draw_text(c, self.d["note"], x - 0.75 * w, y + 0.5 * w + 1.3 * size, "black", size, ctx.st["text_dim"], a, **below)

    def flying(self, ctx, t, z, place):
        c, b, u = ctx.c, self.board, self.unit
        x0, y0 = self.head()
        for i in np.flatnonzero((self.leaves <= t) & (self.lands > t)):
            p = ease_in_out(1 - (self.lands[i] - t) / FLIGHT)
            x1, y1 = place(b.middle[i])
            mx, my = (x0 + x1) / 2 - 90 * u * math.cos(i * 1.7), min(y0, y1) + 0.1 * (y1 - y0) - 60 * u if self.tall else y0 - 50 * u
            x = (1 - p) ** 2 * x0 + 2 * p * (1 - p) * mx + p * p * x1
            y = (1 - p) ** 2 * y0 + 2 * p * (1 - p) * my + p * p * y1
            w = 88 * u * (1 - p) + max(34 * u, min(1.15 * b.size[i] * z, 330 * u)) * p
            self.sprite(c, countries().meta[b.order[i]]["code"], x, y, w, 9 * math.sin(3 * math.pi * p + i) * (1 - p), 1.0)
        if self.reject and self.reject - 0.75 <= t < self.reject + 1.1:
            code = countries().meta[b.next]["code"]
            size = min(1.25 * math.sqrt(area_of(b.next) * abs(sum(_ring_area(q) for q in b.target.outline)) / b.target.km2) * z, 420 * u)
            x1, y1 = place(b.gap)
            if t < self.reject:
                p = ease_in_out(1 - (self.reject - t) / 0.75)
                x, y = x0 + (x1 - x0) * p, y0 + (y1 - y0) * p - 150 * u * math.sin(math.pi * p)
                self.sprite(c, code, x, y, 88 * u + (size - 88 * u) * p, 0, 1.0)
            else:
                s = t - self.reject
                side = 1 if x1 < self.at["x"] else -1
                gfx.circle(c, x1, y1, (60 + 900 * s) * u, "#ff3b30", 0.55 * math.exp(-6 * s), blur=30 * u)
                if code in SACRED:  # a flag that carries a holy text is never thrown or turned: it goes back the way it came
                    p = ease_in_out(clamp01(s / 0.85))
                    self.sprite(c, code, x1 + (x0 - x1) * p, y1 + (y0 - y1) * p, size + (88 * u - size) * p, 0, 1 - clamp01((s - 0.75) / 0.35))
                else:
                    self.sprite(c, code, x1 + side * 520 * s * u, y1 + (-620 * s + 1500 * s * s) * u, size, side * 210 * s,
                                1 - clamp01((s - 0.75) / 0.35))

    @staticmethod
    def sprite(c, code, x, y, w, turn, a):
        if not has_flag(code) or a <= 0.01:
            return
        c.save()
        c.translate(x, y)
        c.rotate(turn)
        shape = skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-w / 2, -w / 3 + 0.07 * w, w, 2 * w / 3), w * 0.07, w * 0.07)
        c.drawRRect(shape, fill_paint("#000000", 0.35 * a, blur=0.05 * w))
        draw_flag(c, code, -w / 2, -w / 3, w, a)
        c.restore()

    def counter(self, ctx, t):
        """How many are in, and how full the target is."""
        c, st, u, b = ctx.c, ctx.st, self.unit, self.board
        k = int(np.count_nonzero(self.lands <= t))
        if t >= self.clear:
            k = int(round(k * (1 - ease_out(clamp01((t - self.clear) / 0.45)))))
        share = b.filled[k]
        gold, halo = accent(st, None), dict(halo=st["halo"], shadow="#000000", shadow_blur=10 * u)
        w = 0.86 * self.spec.W if self.tall else 0.27 * self.spec.W
        x, y = self.at["x"] - w / 2 if self.tall else 0.05 * self.spec.W, self.at["count_y"]
        last = self.lands[k - 1] if k and t < self.clear else -9
        pop = 1 + 0.07 * math.exp(-14 * (t - last)) if k else 1
        size = 168 * u * pop
        draw_text(c, str(k), x, y, "black", size, gold, 1.0, halo_w=16 * u, **halo)
        tx = x + text_width(str(k), "black", 168 * u) + 32 * u
        draw_text(c, "country" if k == 1 else "countries", tx, y, "black", 50 * u, st["text"], 1.0, halo_w=8 * u, **halo)
        if self.d["of"]:
            everyone = len(country_set(self.d["countries"]))
            draw_text(c, f"of {everyone}", tx, y - 56 * u, "black", 42 * u, st["text_dim"], 1.0, halo_w=7 * u, **halo)
        percent = "0%" if not k else "<1%" if share < 0.01 else f"{math.floor(share * 100 + 1e-9)}%"
        right, py = (x + w, y) if self.tall else (x + text_width(percent, "black", 104 * u) + text_width("full", "black", 50 * u)
                                                  + 14 * u, y + 158 * u)
        draw_text(c, "full", right, py, "black", 50 * u, st["text"], 1.0, align="right", halo_w=8 * u, **halo)
        draw_text(c, percent, right - text_width("full", "black", 50 * u) - 14 * u, py, "black", 104 * u, st["text"], 1.0,
                  align="right", halo_w=12 * u, **halo)
        by, bh = y + 26 * u, 26 * u
        panel(c, x, by, w, bh, bh / 2, self._draw.look["bar"], 0.72, shadow=0.0)
        grown = float(np.interp(t, self.lands, b.filled[1:self.shown + 1], left=0.0)) if self.shown else 0.0
        if t >= self.clear:
            grown = share
        if grown > 0.003:
            bar = gfx.rrect_path(x + 4 * u, by + 4 * u, max(bh - 8 * u, (w - 8 * u) * min(grown, 1)), bh - 8 * u, (bh - 8 * u) / 2)
            c.drawPath(bar, fill_paint(gold))

    def label(self, ctx, t):
        """The name of the country that lands, and the stamp for the one that does not fit."""
        c, st, u, b = ctx.c, ctx.st, self.unit, self.board
        x, y = (self.at["x"], self.at["line_y"] - 104 * u) if self.tall else (0.05 * self.spec.W + 230 * u, self.at["line_y"] - 104 * u)
        if self.reject and self.reject <= t < min(self.clear, self.reject + 1.35):
            s = t - self.reject
            i, a = b.next, smooth(s / 0.08) * (1 - smooth((s - 1.1) / 0.25))
            self.pill(ctx, i, f"{countries().meta[i]['name']}: no room!", x, y, 62 * u * (1 + 0.5 * math.exp(-11 * s)), self._draw.look["stamp"], a)
            return
        quiet = t - (t - self.t0) % 0.22  # a name stays long enough to read
        k = int(np.count_nonzero(self.lands <= quiet))
        if k and t < (self.reject or math.inf) - 0.1 and t < self.clear and t < self.lands[k - 1] + (0.6 if k < self.shown else 1.2):
            i = b.order[k - 1]
            self.pill(ctx, i, self.names[k - 1], x, y, 46 * u, st["panel"], 1.0)

    def pill(self, ctx, i, text, x, y, size, color, a):
        c, code = ctx.c, countries().meta[i]["code"]
        fw = 1.3 * size if has_flag(code) else 0
        w = text_width(text, "black", size) + fw + size * (1.5 if fw else 1.0)
        h = 1.62 * size
        x = min(max(x, w / 2 + 24 * self.unit), self.spec.W - w / 2 - 24 * self.unit)
        panel(c, x - w / 2, y - h / 2, w, h, 0.32 * h, color, a * 0.92, shadow=0.4)
        if fw:
            draw_flag(c, code, x - w / 2 + 0.45 * size, y - fw / 3, fw, a)
        draw_text(c, text, x - w / 2 + fw + size * (0.9 if fw else 0.5), y + 0.35 * size, "black", size, "#ffffff", a)
