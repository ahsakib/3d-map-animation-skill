"""Looks through the whole video for mistakes that are easy to miss in proof frames: a name card that points at a country
behind a tower, a tower that runs out of the picture or behind the headline, text on top of other text or at the edge."""
import functools
import itertools

import numpy as np
import skia

from .elements3d import world_at
from .render import Ctx
from .world3d import View3D, countries, equal_earth

STEP = 0.5    # seconds between the moments that are looked at
SMALL = 6     # texts are compared at a sixth of the size
EDGE = 3      # of these small pixels: a text this close to the left or right edge looks cut off
TEXT = {"tag": "name card", "headline": "headline", "caption": "caption", "counter": "counter",
        "credit": "source line", "fit": "counter", "made_with": "line 'Made with Curio Map Studio Lite'"}


@functools.lru_cache(maxsize=None)
def outline(j):
    """The border of country j on the flat map as edges, from a to b, without its far islands."""
    c = countries()
    rings = [c.flat[s:s + n] for (s, n, k), islet in zip(c.rings, c.islet) if k == j and not islet]
    return np.concatenate(rings), np.concatenate([np.roll(r, -1, 0) for r in rings])


def cross(p, q):
    return p[..., 0] * q[..., 1] - p[..., 1] * q[..., 0]


def in_the_way(view, i, heights, there):
    """Does a taller country hide the top of country i? A fast test for the flat map: from the top of country i to the
    camera, the line of sight must not cross the border of country j before it is higher than country j."""
    p, high = countries().main_flat[i], heights[i]
    to_eye, rise = view.eye[:2] - p, max(view.eye[2] - high, 1e-6)
    for j in np.flatnonzero((heights > high) & there):
        way = to_eye * min((heights[j] - high) / rise, 1.0)
        a, b = outline(int(j))
        if j != i and ((cross(way, a - p) * cross(way, b - p) < 0) & (cross(b - a, p - a) * cross(b - a, p + way - a) < 0)).any():
            return True
    return False


class Looker:
    def __init__(self, spec):
        self.spec = spec
        info = skia.ImageInfo.Make(spec.W // SMALL, spec.H // SMALL, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        self.surface = skia.Surface.MakeRaster(info)
        self.seen = {}      # (kind of note, who, who else) -> moments
        self.shown = {}     # who -> moments
        self.frames = {}    # moment -> (camera state, world)
        self.fixed = {}     # moment -> where the texts are that do not move with the map

    def scan(self):
        for t in np.arange(STEP / 2, self.spec.duration, STEP):
            state = self.spec.camera_at(t)[-1][0]
            view = self.spec.make_view(state)
            world = world_at(self.spec, t, view) if view.kind == "3d" else None
            if world:
                view.heights = world.height
            self.frames[t] = state, world
            texts = [(who, self.mask(who, Ctx(self.surface.getCanvas(), view, self.spec, t, world), t)) for who in self.texts(view, t)]
            self.fixed[t] = np.any([mask for who, mask in texts if who[0].layer != "marker"] or [np.zeros((1, 1), bool)], 0)
            for k, (who, mask) in enumerate(texts):
                self.shown.setdefault(who, []).append(t)
                if not mask.any():
                    self.note("out", who, None, t)
                elif who[1] is None and (mask[:, :EDGE].any() or mask[:, -EDGE:].any()):
                    self.note("edge", who, None, t)
                for other, mask2 in texts[:k]:
                    both = np.count_nonzero(mask & mask2)
                    if both > 25 and both > 0.06 * min(np.count_nonzero(mask), np.count_nonzero(mask2)):
                        self.note("clash", other, who, t)
                    elif "marker" not in (who[0].layer, other[0].layer):
                        near = np.any([np.roll(mask, k, 0) for k in (-2, -1, 1, 2)], axis=0) & mask2  # 12 pixels above and below
                        if both > 3 or np.count_nonzero(near.any(0)) > 0.08 * mask.shape[1]:
                            self.note("close", other, who, t)
                if who[1] is not None and mask.any():
                    hider = view.hider(who[1], world.height, world.alpha > 0.5)
                    if hider is not None:
                        self.note("hidden", who, hider, t)
            if world and world.towers:
                self.towers(view, world, texts, t)
        return self

    def texts(self, view, t):
        """(element, country) of every text on screen; the country only for name cards."""
        for el in self.spec.elements:
            if el.kind in TEXT and el.works_in(view.kind) and el.t0 <= t <= el.t1 and el.alpha(t) > 0.6:
                yield from ((el, i) for i in (el.countries if el.kind == "tag" else (None,)))

    def mask(self, who, ctx, t):
        """The area that a text covers, each line filled from the first to the last letter."""
        el, country = who
        ctx.c.clear(skia.ColorTRANSPARENT)
        ctx.c.save()
        ctx.c.scale(1 / SMALL, 1 / SMALL)
        if country is None:
            getattr(el, "texts", el.draw)(ctx, t, 1.0)
        elif ctx.world.alpha[country] > 0.5:
            el.card(ctx, t, 1.0, country)
        ctx.c.restore()
        m = self.surface.toarray()[..., 3] > 150
        return np.maximum.accumulate(m, 1) & np.maximum.accumulate(m[:, ::-1], 1)[:, ::-1]

    def towers(self, view, world, texts, t):
        """The three tallest towers should end inside the picture and not behind a text."""
        for i in np.argsort(-world.height)[:3]:
            x, y, ok = view.country_top(i, float(world.height[i]))
            foot = view.country_top(i, 0.0)[1]
            if not ok or world.alpha[i] < 0.5 or world.height[i] < 0.05 * view.width or not 0 < x < view.W or not 0 < foot < view.H:
                continue
            if y < 0:
                self.note("cut", int(i), None, t)
            for who, mask in texts:
                if who[0].layer != "marker" and 0 <= y < view.H - SMALL and mask[int(y / SMALL), min(int(x / SMALL), mask.shape[1] - 1)]:
                    self.note("covered", int(i), who, t)

    def note(self, what, who, other, t):
        self.seen.setdefault((what, who, other), []).append(t)

    # ------------------------------------------------------------ words
    def name(self, who):
        el, country = who
        text = str(el.d.get("text") or el.d.get("label") or el.d.get("title") or "").replace("*", "").replace("\n", " ")
        text = f' "{text if len(text) < 40 else text[:37] + "..."}"' if text and country is None and "{" not in text else ""
        return f"the {TEXT[el.kind]}{f' of {self.country(country)}' if country is not None else text} ({el.where})"

    @staticmethod
    def country(i):
        return countries().meta[i]["name"]

    def camera(self, country, times):
        """The smallest move of the camera that shows a hidden country, while the other name cards stay visible."""
        scene = self.spec.scene_at(times[-1])
        cam, globe = scene.cam, scene.cam["surface"] == "globe"
        still = [t for t in times if scene.start + scene.td <= t] or times[-1:]
        cards = {i: el for (el, i), when in self.shown.items() if i is not None and set(still) & set(when)}

        def visible(i, east, north, turn, down):
            for t in {still[0], still[-1]}:
                state, world = self.frames[t]
                state = {**state, "turn": state["turn"] + turn, "tilt": state["tilt"] + down}
                if east or north:
                    state["x"], state["y"] = equal_earth(state["lon"] + east, state["lat"] + north)
                view, there = View3D(state, self.spec.W, self.spec.H), world.alpha > 0.5
                x, y, seen = view.country_top(i, float(world.height[i]))
                if not (seen and 0.05 < x / view.W < 0.95 and 0.05 < y / view.H < 0.9) or (
                        view.hider(i, world.height, there) is not None if globe else in_the_way(view, i, world.height, there)):
                    return False
                size, x, y = (float(v) / SMALL for v in (cards[i].d["size"], x + cards[i].d["dx"], y + cards[i].d["dy"]))
                if self.fixed[t][max(int(y - 1.2 * size), 0):max(int(y + 1.2 * size), 0),
                                 max(int(x - 2.5 * size), 0):max(int(x + 2.5 * size), 0)].any():   # the headline is there
                    return False
            return True

        others = [i for i in cards if i != country and visible(i, 0, 0, 0, 0)]
        turns = [s * a for a in (0, 10, 20, 30, 45, 60, 80, 120, 180) for s in (1, -1)][1:-1]
        tries = [x for x in itertools.product([0] if globe else range(-45, 46, 15), [0] if globe else (-10, 0, 10), turns,
                                              range(0, -41, -10)) if any(x) and cam["tilt"] + x[3] >= 0]
        for east, north, turn, down in sorted(tries, key=lambda x: abs(x[0]) + abs(x[1]) + abs(x[2]) + abs(x[3])):
            if all(visible(i, east, north, turn, down) for i in (country, *others)):
                say = []
                if east or north:
                    state = self.frames[still[-1]][0]
                    say.append(f'"center": [{state["lon"] + east:.0f}, {state["lat"] + north:.0f}]')
                if turn:
                    say.append(f'"turn": {(cam["turn"] + turn + 180) % 360 - 180:g}')
                if down:
                    say.append(f'"tilt": {cam["tilt"] + down:g}')
                return f"With {', '.join(say)} in the camera of scene {scene.index} it is visible."
        return "No camera shows it together with the others. Give it a scene of its own, make the towers lower (\"height\") or leave this name card out."

    def notes(self):
        out = []
        for (what, who, other), times in self.seen.items():
            total = len(self.shown.get(who, times))
            when = f"{max(times[0] - STEP / 2, 0):.1f}-{min(times[-1] + STEP / 2, self.spec.duration):.1f} s"
            if what == "hidden" and len(times) > total / 3:
                there = self.country(who[1])
                out.append((times[0], f"{when}: the tower of {self.country(other)} hides {there}, so {self.name(who)} points at the wrong country. "
                                      + self.camera(who[1], times)))
            elif what == "out" and len(times) == total:
                out.append((times[0], f"{when}: {self.name(who)}: outside the picture"))
            elif what == "edge":
                out.append((times[0], f"{when}: {self.name(who)} reaches the edge of the picture. Make it smaller (\"size\") or break the line (\\n)"))
            elif what == "clash":
                out.append((times[0], f"{when}: {self.name(who)} and {self.name(other)} lie on top of each other. Move one of them "
                                      "or show them at different times"))
            elif what == "close" and ("clash", who, other) not in self.seen:
                out.append((times[0], f"{when}: {self.name(who)} and {self.name(other)} touch. Leave more room between them"))
            elif what == "cut" and len(times) > 1:
                out.append((times[0], f"{when}: the tower of {self.country(who)} runs out of the picture at the top. Show more of the map "
                                      "(\"width_km\"), move the map down (\"map_y\") or make the towers lower (\"height\")"))
            elif what == "covered" and len(times) > 1:
                out.append((times[0], f"{when}: the top of the tower of {self.country(who)} is behind {self.name(other)}. Show more of the map "
                                      "(\"width_km\"), move the map down (\"map_y\") or move the text"))
        return [text for _, text in sorted(out, key=lambda n: n[0])]


def look(spec):
    """Warnings about what a viewer would see, with a way to correct it."""
    return Looker(spec).scan().notes()
