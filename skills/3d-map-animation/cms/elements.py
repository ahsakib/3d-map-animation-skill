"""Timeline elements. Each element has a start/end inside its scene and draws itself on a frame."""

import skia

from . import gfx
from .gfx import clamp01, draw_text, ease_out, fill_paint, metrics, panel, text_width
from .lite import PAID, full
from .scene import SpecError
from .styles import accent

REGISTRY = {}


def register(name, layer):
    def deco(cls):
        cls.kind = name
        cls.layer = layer
        REGISTRY[name] = cls
        return cls
    return deco


def make_element(d, scene, spec, where):
    if not isinstance(d, dict) or "type" not in d:
        raise SpecError(f"{where}: each element needs a \"type\"")
    cls = REGISTRY.get(d["type"])
    if cls is None:
        if d["type"] in PAID:
            raise SpecError(f"{where}: " + full(f"The element {d['type']!r}"))
        raise SpecError(f"{where}: unknown element type {d['type']!r}. Known types: {', '.join(sorted(set(REGISTRY) - {'made_with'}))}")
    for k in cls.required:
        if k not in d:
            raise SpecError(f"{where} ({d['type']}): missing \"{k}\"")
    try:
        return cls(d, scene, spec, where)
    except SpecError as e:
        raise SpecError(f"{where} ({d['type']}): {e}")


class Element:
    kinds = ("globe", "flat", "3d")  # cameras this element works with
    required = ()
    defaults = {}
    fade_in = 0.35
    fade_out = 0.3

    def __init__(self, d, scene, spec, where):
        self.d = dict(self.defaults)
        self.d.update(d)
        self.spec = spec
        self.where = where
        self.scene = scene
        span = scene.duration if scene else spec.duration + 1.0
        self.t0 = self.moment(self.d.get("start", 0.0))
        self.t1 = self.moment(self.d["end"] if self.d.get("end") is not None else span)
        self.fin = float(self.d.get("fade_in", self.fade_in))
        self.fout = float(self.d.get("fade_out", self.fade_out))
        if self.t1 <= self.t0:
            raise SpecError("end must be after start")
        self.setup()

    @classmethod
    def works_in(cls, camera):
        """Texts, numbers and pictures also work in scenes without a map."""
        return camera in cls.kinds or camera == "plain" and cls.layer in ("ui", "top") and cls.kinds == Element.kinds

    def moment(self, value):
        """A time in the spec -> seconds in the video. Numbers count from the start of the scene, "@word" is the moment
        the word is spoken."""
        if isinstance(value, str) and value.strip().startswith("@"):
            return self.spec.spoken(value, self.scene)
        return (self.scene.start if self.scene else 0.0) + float(value)

    def setup(self):
        pass

    def alpha(self, t):
        return gfx.envelope(t, self.t0, self.t1, self.fin, self.fout)

    def col(self, ctx, key="color", default=None):
        return accent(ctx.st, self.d.get(key) or default)

    def words(self):
        """Words a viewer must read (for pacing checks)."""
        return 0


# ---------------------------------------------------------------- text helpers
def wrap_lines(text, key, size, max_w):
    """Plain text -> lines. "\\n" starts a new line, and words that do not fit move to the next one."""
    lines = []
    for part in str(text).split("\n"):
        cur = part if text_width(part, key, size) <= max_w else ""
        for word in [] if cur else part.split():
            if cur and text_width(f"{cur} {word}", key, size) > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        lines.append(cur)
    return lines


def rich_layout(text, key, em_key, size, max_w, max_lines, em_scale=1.0, tracking=0.0, min_size=22):
    s = float(size)
    while True:
        words = gfx.parse_rich(text)
        space = text_width(" ", key, s)
        lines, cur, cw = [], [], 0.0
        for wd, em in words:
            if wd == "\n":
                lines.append((cur, cw))
                cur, cw = [], 0.0
                continue
            k, sz = (em_key, s * em_scale) if em else (key, s)
            w = text_width(wd, k, sz, tracking)
            add = w if not cur else space + w
            if cur and cw + add > max_w:
                lines.append((cur, cw))
                cur, cw = [(wd, em, w)], w
            else:
                cur.append((wd, em, w))
                cw += add
        if cur:
            lines.append((cur, cw))
        ok = len(lines) <= max_lines and all(w <= max_w + 0.5 for _, w in lines)
        if ok or s <= min_size:
            return s, lines, space
        s *= 0.95


def draw_rich(c, text, x, top, max_w, size, t, a, *, key, em_key, color, em_color, align="center",
              em_scale=1.0, line_h=1.1, max_lines=3, stagger=0.06, dur=0.55, rise=0.32, shadow=True,
              tracking=0.0, halo=None, halo_w=0.0):
    """Word-by-word reveal of *rich* text. Returns the bottom y of the block."""
    s, lines, space = rich_layout(text, key, em_key, size, max_w, max_lines, em_scale, tracking)
    asc, desc, cap, xh = metrics(key, s)
    y = top + cap
    i = 0
    for words, lw in lines:
        xx = x - lw / 2 if align == "center" else (x - lw if align == "right" else x)
        for wd, em, ww in words:
            p = 1.0 if t is None else clamp01((t - i * stagger) / dur)
            e = ease_out(p, 3)
            wa = a * clamp01(p * 1.8)
            dy = (1 - e) * s * rise
            k, sz, cl = (em_key, s * em_scale, em_color) if em else (key, s, color)
            draw_text(c, wd, xx, y + dy, k, sz, cl, wa, tracking=tracking,
                      shadow="#000000" if shadow else None, shadow_blur=s * 0.16, shadow_dy=s * 0.05,
                      halo=halo, halo_w=halo_w)
            xx += ww + space
            i += 1
        y += s * line_h
    return y - s * line_h + desc


def count_words(text):
    return len([w for w in str(text).replace("*", " ").split() if w.strip()])


def kicker(c, st, text, x, y, a, col, align, p):
    text = text.upper()
    size, key, tr = 27.0, "black", 0.16
    w = text_width(text, key, size, tr)
    padx, h = 22.0, 50.0
    bw = w + 2 * padx
    left = x - bw / 2 if align == "center" else x
    c.save()
    c.clipRect(skia.Rect.MakeXYWH(left - 30, y - 30, (bw + 60) * ease_out(p, 3), h + 70), skia.ClipOp.kIntersect, True)
    panel(c, left, y, bw, h, h / 2, col, a, shadow=0.35)
    draw_text(c, text, left + padx, y + h / 2, key, size, st.get("kicker_text", "#08161c"), a, tracking=tr,
              anchor="middle")
    c.restore()
    return h


PRESETS = {
    "date_line": "International Date Line", "equator": "Equator", "tropic_of_cancer": "Tropic of Cancer",
    "tropic_of_capricorn": "Tropic of Capricorn", "arctic_circle": "Arctic Circle",
    "antarctic_circle": "Antarctic Circle",
}


# ---------------------------------------------------------------- screen (UI) elements
@register("headline", "ui")
class Headline(Element):
    required = ("text",)
    defaults = dict(kicker=None, y=230, size=96, max_lines=3, align="center", width=920, color=None,
                    em_color=None, em_scale=1.12, stagger=0.07, kicker_color=None, outline=None)

    def words(self):
        return count_words(self.d["text"]) + count_words(self.d.get("kicker") or "")

    def draw(self, ctx, t, a):
        c, d, st = ctx.c, self.d, ctx.st
        lt = t - self.t0
        if float(d["stagger"]) <= 0 and self.fin <= 0:
            lt = 99.0  # complete from the first frame, for the opening of a Short
        x = ctx.W / 2 if d["align"] == "center" else 80.0
        y = float(d["y"])
        if d["kicker"]:
            h = kicker(c, st, d["kicker"], x, y, a, accent(st, d["kicker_color"]), d["align"], clamp01(lt / 0.45))
            y += h + 26
        draw_rich(c, d["text"], x, y, float(d["width"]), float(d["size"]), lt - 0.12, a,
                  key=st["fonts"]["head"], em_key=st["fonts"]["em"], color=d["color"] or st["text"],
                  em_color=accent(st, d["em_color"]), align=d["align"], em_scale=float(d["em_scale"]),
                  max_lines=int(d["max_lines"]), stagger=float(d["stagger"]), line_h=1.06, halo=st["halo"],
                  halo_w=float(d["size"]) * float(st.get("outline", 0) if d["outline"] is None else d["outline"]))


@register("caption", "ui")
class Caption(Element):
    required = ("text",)
    defaults = dict(y=1440, size=46, width=860, max_lines=3, panel=True, align="center", color=None,
                    em_color=None)

    def words(self):
        return count_words(self.d["text"])

    def draw(self, ctx, t, a):
        c, d, st = ctx.c, self.d, ctx.st
        lt = t - self.t0
        key, em_key = st["fonts"]["body"], "black"
        s, lines, space = rich_layout(d["text"], key, em_key, float(d["size"]), float(d["width"]), int(d["max_lines"]))
        asc, desc, cap, xh = metrics(key, s)
        lh = s * 1.24
        block = cap + (len(lines) - 1) * lh
        padx, pady = 42.0, 34.0
        bw = max(w for _, w in lines) + 2 * padx
        bh = block + 2 * pady + desc * 0.4
        appear = ease_out(clamp01(lt / 0.45), 3)
        cy = float(d["y"]) + (1 - appear) * 26
        top = cy - bh / 2
        if d["panel"]:
            panel(c, ctx.W / 2 - bw / 2, top, bw, bh, 30, st["panel"], a * st["panel_alpha"] * appear, shadow=0.45)
            c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(ctx.W / 2 - 34, top - 3, 68, 6), 3, 3),
                        fill_paint(accent(st, d["em_color"]), a * appear))
        draw_rich(c, d["text"], ctx.W / 2, top + pady + desc * 0.2, bw - 2 * padx + 1, s, lt - 0.12, a,
                  key=key, em_key=em_key, color=d["color"] or st["text"], em_color=accent(st, d["em_color"]),
                  max_lines=int(d["max_lines"]) + 1, stagger=0.028, dur=0.35, rise=0.18, shadow=not d["panel"],
                  line_h=1.24)


@register("credit", "top")
class Credit(Element):
    required = ("text",)
    defaults = dict(y=1655, size=22, align="center", opacity=0.62)
    fade_in = 0.0

    def draw(self, ctx, t, a):
        d, size, y = self.d, float(self.d["size"]), float(self.d["y"])
        x, room = (ctx.W / 2, ctx.W - 100) if d["align"] == "center" else (70.0, ctx.W - 140)
        lines = wrap_lines(d["text"], "bold", size, room)
        if len(lines) > 1:  # more lines go below the first one, but stay in the picture
            y = min(y, ctx.H - 14 - 1.4 * size * (len(lines) - 1))
        for i, line in enumerate(lines):
            draw_text(ctx.c, line, x, y + 1.4 * size * i, "bold", size, ctx.st["text"], a * float(d["opacity"]),
                      align=d["align"], halo=ctx.st["halo"], halo_w=4)


@register("made_with", "top")
class MadeWith(Element):
    """The small line that pays for the free version."""
    fade_in = 0.0
    fade_out = 0.0

    def draw(self, ctx, t, a):
        portrait = ctx.H > ctx.W
        x, y, align = (ctx.W / 2, 100, "center") if portrait else (ctx.W - 36, ctx.H - 28, "right")
        draw_text(ctx.c, "Made with Curio Map Studio Lite", x, y, "bold", 30 if portrait else 26, "#ffffff", 0.72, align=align,
                  halo="#070b1e", halo_w=5)
