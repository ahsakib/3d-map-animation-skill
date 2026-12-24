"""Looks through the whole video for mistakes that are easy to miss in proof frames: a name card that points at a country
behind a tower, a tower that runs out of the picture or behind the headline, and text on top of other text."""
import numpy as np
import skia

from .elements3d import world_at
from .render import Ctx
from .world3d import View3D, countries

STEP = 0.5    # seconds between the moments that are looked at
SMALL = 6     # texts are compared at a sixth of the size
TEXT = {"tag": "name card", "headline": "headline", "caption": "caption", "counter": "counter",
        "credit": "source line", "made_with": "line 'Made with Curio Map Studio Lite'"}


class Looker:
    def __init__(self, spec):
        self.spec = spec
        info = skia.ImageInfo.Make(spec.W // SMALL, spec.H // SMALL, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        self.surface = skia.Surface.MakeRaster(info)
        self.seen = {}      # (kind of note, who, who else) -> moments
        self.shown = {}     # who -> moments
        self.frames = {}    # moment -> (camera state, world)

    def scan(self):
        for t in np.arange(STEP / 2, self.spec.duration, STEP):
            state = self.spec.camera_at(t)[-1][0]
            view = self.spec.make_view(state)
            world = world_at(self.spec, t, view) if view.kind == "3d" else None
            if world:
                view.heights = world.height
            self.frames[t] = state, world
            texts = [(who, self.mask(who, Ctx(self.surface.getCanvas(), view, self.spec, t, world), t)) for who in self.texts(view, t)]
            for k, (who, mask) in enumerate(texts):
                self.shown.setdefault(who, []).append(t)
                if not mask.any():
                    self.note("out", who, None, t)
                for other, mask2 in texts[:k]:
                    both = np.count_nonzero(mask & mask2)
                    if both > 25 and both > 0.06 * min(np.count_nonzero(mask), np.count_nonzero(mask2)):
                        self.note("clash", other, who, t)
                    elif "marker" not in (who[0].layer, other[0].layer):
                        near = np.any([np.roll(mask, k, 0) for k in (-2, -1, 1, 2)], axis=0) & mask2  # 12 pixels above and below
                        if np.count_nonzero(near.any(0)) > 0.08 * mask.shape[1]:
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
            if el.kind in TEXT and view.kind in el.kinds and el.t0 <= t <= el.t1 and el.alpha(t) > 0.6:
                yield from ((el, i) for i in (el.countries if el.kind == "tag" else (None,)))

    def mask(self, who, ctx, t):
        """The area that a text covers, each line filled from the first to the last letter."""
        el, country = who
        ctx.c.clear(skia.ColorTRANSPARENT)
        ctx.c.save()
        ctx.c.scale(1 / SMALL, 1 / SMALL)
        if country is None:
            el.draw(ctx, t, 1.0)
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
        """The smallest turn, or the smallest step towards a look from above, that shows a hidden country."""
        scene = self.spec.scene_at(times[-1])
        still = [t for t in times if scene.start + scene.td <= t] or times[-1:]
        together = {i for t in still for (_, i), when in self.shown.items() if i is not None and t in when} | {country}
        turns = [s * a for a in range(6, 73, 6) for s in (1, -1)]
        for key, steps in (("turn", turns), ("tilt", range(-6, -43, -6))):
            for step in steps:
                ok = scene.cam[key] + step >= 0 or key == "turn"
                for t in {still[0], still[-1]} if ok else ():
                    state, world = self.frames[t]
                    view = View3D({**state, key: state[key] + step}, self.spec.W, self.spec.H)
                    for i in together:
                        x, y, seen = view.country_top(i, float(world.height[i]))
                        ok = ok and seen and 0.05 < x / view.W < 0.95 and 0.05 < y / view.H < 0.9 \
                            and view.hider(i, world.height, world.alpha > 0.5) is None
                if ok:
                    value = scene.cam[key] + step
                    return f"With \"{key}\": {(value + 180) % 360 - 180 if key == 'turn' else value:g} in the camera of scene {scene.index} it is visible."
        return "Show it from another side (\"turn\"), more from above (a smaller \"tilt\"), or leave this name card out."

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
                out.append((times[0], f"{when}: {self.name(who)} is outside the picture"))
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
