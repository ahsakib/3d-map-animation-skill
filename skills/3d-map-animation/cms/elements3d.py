"""Elements for scenes with a 3D camera.

towers change what the countries look like; tag and counter draw on top of them.
"""
import math
import string

import numpy as np
import skia

from . import gfx
from .data3d import Table, country_set, write_number
from .elements import Element, count_words, register
from .gfx import clamp01, draw_text, ease_in_out, ease_out_back, metrics, panel, smooth, stroke_paint, text_width
from .scene import SpecError
from .styles import accent
from .world3d import countries, flag_image, has_flag

ANTARCTICA = "AQ"  # stays off the flat map unless layers.antarctica is true
LINEAR = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)


# ---------------------------------------------------------------- the state of the world
class World:
    """What every country looks like at one moment. Elements write into these arrays, the renderer reads them."""

    def __init__(self, spec, view):
        c, layers = countries(), spec.layers
        self.globe, self.width, self.portrait = view.globe, view.width, view.H > view.W
        self.ground = view.low
        self.height = np.full(c.n, self.ground)
        self.flag = np.full(c.n, 1.0 if layers.get("flags", True) else 0.0)
        self.alpha = np.ones(c.n)
        self.glow = np.zeros(c.n)
        self.tint = np.zeros((c.n, 4))
        if not layers.get("territories", True):
            self.alpha[~c.un] = 0.0
        self.alpha[c.index[ANTARCTICA]] = float(layers.get("antarctica", view.globe))
        self.towers = None     # the towers element in charge
        self.source = None     # the towers or paint element that the numbers come from, its year and the numbers
        self.year = None
        self.values = np.full(c.n, np.nan)
        self.left = int(c.un.sum())

    @property
    def shown(self):
        """The year on screen. The numbers on screen belong to it, so that each of them is in the table."""
        return None if self.year is None else math.floor(self.year + 0.5)

    def paint(self, amount, color):
        """Lay a colour over the countries; amount is 0..1 per country."""
        old = self.tint[:, 3] * (1 - amount)
        total = amount + old
        safe = np.maximum(total, 1e-9)[:, None]
        self.tint[:, :3] = (np.asarray(color) * amount[:, None] + self.tint[:, :3] * old[:, None]) / safe
        self.tint[:, 3] = total

    def text(self, template, country=None):
        """Fill in {year} {total} {left} {removed} and, for one country, {name} {value} {rank}."""
        if "{" not in template:
            return template
        c, write = countries(), self.source.write if self.source else write_number
        fields = {"left": self.left, "removed": int(c.un.sum()) - self.left,
                  "year": "" if self.year is None else f"{self.shown:d}",
                  "total": write(self.source.table.total(self.shown, self.source.mask)) if self.source else ""}
        if country is not None:
            v = self.values[country]
            fields.update(name=c.meta[country]["name"], value=write(v),
                          rank=int(np.nansum(self.values > v)) + 1 if np.isfinite(v) else "")
        return template.format(**fields)


def live_text(template, one_country=False):
    """Check the {fields} of a text when the spec is loaded, so that a typing mistake shows up at once."""
    known = {"year", "total", "left", "removed"} | ({"name", "value", "rank"} if one_country else set())
    try:
        used = {name for _, name, _, _ in string.Formatter().parse(template) if name is not None}
    except ValueError as e:
        raise SpecError(f"cannot read {template!r}: {e}")
    if used - known:
        raise SpecError(f"unknown field {{{sorted(used - known)[0]}}} in {template!r}. Known fields: "
                        + ", ".join("{%s}" % k for k in sorted(known)))


def world_at(spec, t, view):
    world = World(spec, view)
    for cls in (Towers,):
        group = [e for e in spec.elements if isinstance(e, cls)]
        if group:
            cls.run(world, sorted(group, key=lambda e: e.t0), t)
    return world


def handover(group, t):
    """-> [(element, weight per country)]. An element fades in and out on its own, but when another one of the same
    kind is still there, or ends right when this one starts, the two blend directly."""
    now = [e for e in group if e.t0 <= t <= e.t1]
    if not now:
        return []
    cur = now[-1]
    before = [e for e in group if e.t0 < cur.t0 and e.t1 >= min(t, cur.t0 + 0.05) - 0.1]
    under = [e for e in before if e.t1 >= t] or [e for e in before if e.t1 >= cur.t0 - 0.05]
    w = cur.entrance(t)
    if not any(cur.t0 < e.t0 <= cur.t1 + 0.05 for e in group) and cur.t1 < cur.spec.duration + 0.5:
        w = w * smooth((cur.t1 - t) / max(cur.fout, 1e-3))
    return [(under[-1], 1 - w), (cur, w)] if under else [(cur, w)]


class WorldElement(Element):
    """Base of the elements that change countries instead of drawing on the picture."""
    kinds = ("3d",)
    fade_in = 0.6
    fade_out = 0.5

    def entrance(self, t):
        return ease_in_out((t - self.t0) / max(self.fin, 1e-3))

    def pick(self, key):
        """The countries listed under a key of the spec, as a mask."""
        mask = np.zeros(countries().n)
        try:
            mask[country_set(self.d[key])] = 1
        except ValueError as e:
            raise SpecError(str(e))
        return mask


def load_table(spec, d):
    """Read a data file once per spec, relative to the spec file."""
    where = d.get("where")
    key = (str(d["data"]), d.get("column"), tuple(sorted(where.items())) if where else None)
    if key not in spec.tables:
        path = spec.base_dir / str(d["data"])
        if not path.exists():
            raise SpecError(f"data file not found: {path}")
        try:
            spec.tables[key] = Table(path, d.get("column"), where)
        except ValueError as e:
            raise SpecError(str(e))
    return spec.tables[key]


class YearClock:
    """The "year" key: one year, or a list of [time, year] pairs with times written like "start" and "end"."""

    def __init__(self, element, value, table):
        self.moves = isinstance(value, (list, tuple))
        if self.moves and not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in value):
            raise SpecError("year must be a number or a list of [time, year] pairs")
        if value is None:
            value = table.years[-1] if len(table.years) else None
        pairs = sorted([element.moment(at), year] for at, year in value) if self.moves else [[0, value]]
        self.times, self.values = [p[0] for p in pairs], [p[1] for p in pairs]

    def at(self, t):
        return float(np.interp(t, self.times, self.values)) if self.values[0] is not None else None

    def every(self):
        """All the years that can appear, for a scale that does not change during the video."""
        if self.values[0] is None:
            return [None]
        a, b = min(self.values), max(self.values)
        return [a] if a == b else np.arange(a, b + 0.5, max(1.0, (b - a) / 200))


@register("towers", "world")
class Towers(WorldElement):
    """Every country as tall as its number."""
    required = ("data",)
    defaults = dict(column=None, where=None, year=None, height=None, scale="linear", only=None, max=None, grow=1.6,
                    stagger=0.0, format="short", prefix="", suffix="", decimals=None)

    def setup(self):
        d = self.d
        if d.get("end") is None:  # towers stay until the next towers element or the end of the video
            self.t1 = self.spec.duration + 1.0
        self.table = load_table(self.spec, d)
        self.clock = YearClock(self, d["year"], self.table)
        if d["scale"] not in ("linear", "sqrt"):
            raise SpecError("scale must be linear or sqrt")
        self.mask = self.pick("only") if d["only"] else np.ones(countries().n)
        tops = [np.nanmax(np.where(self.mask > 0, np.nan_to_num(self.table.at(y)), 0)) for y in self.clock.every()]
        self.top = float(d["max"] or max(tops))
        if self.top <= 0:
            raise SpecError("all numbers are zero or negative")
        order = np.argsort(np.argsort(np.nan_to_num(self.table.at(self.clock.values[0])) * self.mask))
        self.delay = float(d["stagger"]) * order / countries().n

    def write(self, v):
        text = write_number(v, self.d["format"], self.d["decimals"])
        return text if text == "no data" else f"{self.d['prefix']}{text}{self.d['suffix']}"

    def entrance(self, t):
        """Rises with a small overshoot, like a spring. Without growing the towers stand from the first frame on."""
        since, grow = t - self.t0 - self.delay, float(self.d["grow"])
        p = np.clip(since / grow, 0, 1) if grow > 0 else np.where(since >= 0, 1.0, 0.0)
        return 1 - (1 - p) ** 3.4 * np.cos(7 * p)

    def heights(self, t, tallest):
        share = np.clip(np.nan_to_num(self.table.at(self.clock.at(t))) / self.top, 0, None)
        return (np.sqrt(share) if self.d["scale"] == "sqrt" else share) * self.mask * float(self.d["height"] or tallest)

    @staticmethod
    def run(world, group, t):
        pairs = handover(group, t)
        if pairs:
            tallest = 0.6 if world.globe else 1.6 if world.portrait else 0.9
            world.height = world.height + np.maximum(sum(e.heights(t, tallest) * w for e, w in pairs), 0)
            cur = pairs[-1][0]
            world.towers = world.source = cur
            world.year = cur.clock.at(t)
            world.values = np.where(cur.mask > 0, cur.table.at(world.shown), np.nan)


# ---------------------------------------------------------------- on top of the picture
def draw_flag(c, code, x, y, w, a=1.0, border="#ffffff"):
    """A flag with rounded corners, top left corner at x, y."""
    h = w * 2 / 3
    shape = skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(x, y, w, h), w * 0.07, w * 0.07)
    c.save()
    c.clipRRect(shape, True)
    c.drawImageRect(flag_image(code), skia.Rect.MakeXYWH(x, y, w, h), LINEAR, skia.Paint(AntiAlias=True, Alphaf=float(a)))
    c.restore()
    c.drawRRect(shape, stroke_paint(border, max(1.5, w * 0.022), a * 0.9))


@register("tag", "marker")
class Tag(Element):
    """A name card with the flag, on a pole above a country."""
    kinds = ("3d",)
    required = ("country",)
    defaults = dict(text="{name}", sub=None, color=None, size=46, dx=0, dy=-110, flag=True)

    def setup(self):
        try:
            self.countries = country_set(self.d["country"])
        except ValueError as e:
            raise SpecError(str(e))
        for key in ("text", "sub"):
            live_text(str(self.d[key] or ""), one_country=True)

    def words(self):
        return count_words(self.d["text"]) + count_words(self.d["sub"] or "")

    def draw(self, ctx, t, a):
        for i in self.countries:
            if ctx.world.alpha[i] > 0.5:
                self.card(ctx, t, a, i)

    def card(self, ctx, t, a, i):
        d, c, st = self.d, ctx.c, ctx.st
        x, y, seen = ctx.view.country_top(i, float(ctx.world.height[i]))
        if not seen or not -100 < x < ctx.W + 100:
            return
        code = countries().meta[i]["code"]
        size, key = float(d["size"]), "black"
        text = ctx.world.text(str(d["text"]), i)
        sub = ctx.world.text(str(d["sub"]), i) if d["sub"] else None
        small = size * 0.72
        with_flag = d["flag"] and has_flag(code)
        fw = size * 1.5 if with_flag else 0
        pad = size * 0.5
        w = max(text_width(text, key, size), text_width(sub, "bold", small) if sub else 0) + fw + pad * (3 if fw else 2)
        h = size * (2.4 if sub else 1.6)
        grow = 0.85 + 0.15 * ease_out_back(clamp01((t - self.t0) / 0.4))
        bx = min(max(x + float(d["dx"]) - w / 2, 24.0), ctx.W - 24.0 - w)
        by = y + float(d["dy"]) - h / 2
        line = accent(st, d["color"])
        c.drawLine(x, y, min(max(x + float(d["dx"]), bx + 20), bx + w - 20), by + h / 2, stroke_paint(line, max(2.5, size * 0.07), a))
        gfx.circle(c, x, y, size * 0.13, line, a)
        c.save()
        c.translate(bx + w / 2, by + h / 2)
        c.scale(grow, grow)
        c.translate(-w / 2, -h / 2)
        panel(c, 0, 0, w, h, h * 0.26, st["panel"], a * 0.94, shadow=0.45, border=line, border_a=1.0)
        if fw:
            draw_flag(c, code, pad, h / 2 - fw / 3, fw, a)
        tx = pad + (fw + pad if fw else 0)
        cap = metrics(key, size)[2]
        if sub:
            draw_text(c, text, tx, h * 0.44, key, size, st["text"], a)
            draw_text(c, sub, tx, h * 0.44 + small * 1.24, "bold", small, line, a)
        else:
            draw_text(c, text, tx, h / 2 + cap / 2, key, size, st["text"], a)
        c.restore()


@register("counter", "ui")
class Counter(Element):
    """Big live text such as "{year}" or "{left}", with a second line below."""
    kinds = ("3d",)
    required = ("text",)
    defaults = dict(sub=None, x=None, y=420, size=200, sub_size=None, align="center", color=None, change=None,
                    change_color="sky", change_sub=None)

    def setup(self):
        for key in ("text", "sub", "change_sub"):
            live_text(str(self.d[key] or ""))

    def draw(self, ctx, t, a):
        d, c, st, w = self.d, ctx.c, ctx.st, ctx.world
        size = float(d["size"])
        x = float(d["x"]) if d["x"] is not None else ctx.W / 2 if d["align"] == "center" else 70.0
        sub, color = d["sub"], accent(st, d["color"])
        if d["change"] is not None and w.year is not None and w.year >= float(d["change"]) + 0.5:  # e.g. forecasts
            sub, color = d["change_sub"] or sub, accent(st, d["change_color"])
        outline = dict(halo=st["halo"], shadow="#000000", shadow_blur=size * 0.1)
        draw_text(c, w.text(str(d["text"])), x, float(d["y"]), "black", size, color, a, align=d["align"], halo_w=size * 0.09,
                  **outline)
        if sub:
            small = float(d["sub_size"] or size * 0.36)
            draw_text(c, w.text(str(sub)), x, float(d["y"]) + small * 1.3, "black", small, st["text"], a, align=d["align"],
                      halo_w=small * 0.14, **outline)
