"""Drawing helpers: colours, easing, fonts (HarfBuzz shaping), text layout, glow strokes, panels."""
import functools
import re
from pathlib import Path

import numpy as np
import skia
import uharfbuzz as hb

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "fonts"
FONT_FILES = {
    "black": "Lato-Black.ttf",
    "bold": "Lato-Bold.ttf",
    "regular": "Lato-Regular.ttf",
    "italic": "Lato-Italic.ttf",
    "serif": "DMSerifDisplay-Regular.ttf",
    "serif-italic": "DMSerifDisplay-Italic.ttf",
    "mono": "IBMPlexMono-SemiBold.ttf",
    "mono-medium": "IBMPlexMono-Medium.ttf",
}


# ---------------------------------------------------------------- colour / paint
@functools.lru_cache(None)
def rgb(c):
    if isinstance(c, (tuple, list)):
        return tuple(float(x) for x in c[:3])
    s = c.lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def col4(c, a=1.0):
    r, g, b = rgb(c)
    return skia.Color4f(r, g, b, max(0.0, min(1.0, a)))


def mix(c1, c2, t):
    a, b = rgb(c1), rgb(c2)
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def fill_paint(c, a=1.0, blur=0.0):
    p = skia.Paint(AntiAlias=True)
    p.setColor4f(col4(c, a))
    if blur > 0:
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, blur))
    return p


def stroke_paint(c, width, a=1.0, blur=0.0, cap="round", join="round", dash=None, trim=None):
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kStroke_Style, StrokeWidth=float(width))
    p.setColor4f(col4(c, a))
    p.setStrokeCap({"round": skia.Paint.kRound_Cap, "butt": skia.Paint.kButt_Cap,
                    "square": skia.Paint.kSquare_Cap}[cap])
    p.setStrokeJoin({"round": skia.Paint.kRound_Join, "miter": skia.Paint.kMiter_Join,
                     "bevel": skia.Paint.kBevel_Join}[join])
    effects = []
    if dash:
        effects.append(skia.DashPathEffect.Make(list(map(float, dash)), 0.0))
    if trim is not None and (trim[0] > 0 or trim[1] < 1):
        effects.append(skia.TrimPathEffect.Make(float(trim[0]), float(trim[1])))
    if len(effects) == 1:
        p.setPathEffect(effects[0])
    elif len(effects) == 2:
        p.setPathEffect(skia.PathEffect.MakeCompose(effects[0], effects[1]))
    if blur > 0:
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, blur))
    return p


# ---------------------------------------------------------------- easing
def clamp01(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def ease_out(t, p=3):
    t = clamp01(t)
    return 1 - (1 - t) ** p


def ease_in_out(t):
    t = clamp01(t)
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_back(t, s=1.70158):
    t = clamp01(t)
    t -= 1
    return t * t * ((s + 1) * t + s) + 1


def smooth(t):
    t = clamp01(t)
    return t * t * (3 - 2 * t)


def envelope(t, t0, t1, fin=0.35, fout=0.3):
    """0..1 visibility: fade in after t0, fade out before t1."""
    if t < t0 or t > t1:
        return 0.0
    a = 1.0
    if fin > 0:
        a = min(a, ease_out((t - t0) / fin, 2))
    if fout > 0 and t1 < 1e8:
        a = min(a, smooth((t1 - t) / fout))
    return a


# ---------------------------------------------------------------- fonts / shaping
@functools.lru_cache(None)
def _font_mgr():
    # Load our bundled fonts directly; this skips the system font scan (fontconfig) entirely.
    try:
        return skia.FontMgr.New_Custom_Empty()
    except Exception:  # pragma: no cover - older skia-python
        return None


@functools.lru_cache(None)
def typeface(key):
    f = FONTS / FONT_FILES.get(key, key)
    mgr = _font_mgr()
    tf = mgr.makeFromFile(str(f)) if mgr is not None else skia.Typeface.MakeFromFile(str(f))
    if tf is None:
        raise FileNotFoundError(f"font not found: {f}")
    return tf


@functools.lru_cache(None)
def _hb_font(key):
    face = hb.Face(hb.Blob.from_file_path(str(FONTS / FONT_FILES.get(key, key))))
    return hb.Font(face), face.upem


@functools.lru_cache(maxsize=4096)
def _shape(text, key):
    """Shape text in font units: returns (glyphs, x positions, y offsets, total advance)."""
    f, upem = _hb_font(key)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(f, buf, {"kern": True, "liga": True})
    g, xs, ys = [], [], []
    x = 0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        g.append(info.codepoint)
        xs.append(x + pos.x_offset)
        ys.append(-pos.y_offset)
        x += pos.x_advance
    return tuple(g), np.array(xs, float) / upem, np.array(ys, float) / upem, x / upem


@functools.lru_cache(maxsize=256)
def skfont(key, size):
    f = skia.Font(typeface(key), float(size))
    f.setSubpixel(True)
    f.setEdging(skia.Font.Edging.kAntiAlias)
    f.setHinting(skia.FontHinting.kNone)
    f.setLinearMetrics(True)
    return f


@functools.lru_cache(maxsize=64)
def metrics(key, size):
    m = skfont(key, size).getMetrics()
    return -m.fAscent, m.fDescent, m.fCapHeight, m.fXHeight


def text_width(text, key, size, tracking=0.0):
    if not text:
        return 0.0
    g, xs, ys, adv = _shape(text, key)
    return adv * size + tracking * size * max(len(g) - 1, 0)


def make_blob(text, key, size, tracking=0.0):
    if not text:
        return None, 0.0
    g, xs, ys, adv = _shape(text, key)
    if not g:
        return None, 0.0
    b = skia.TextBlobBuilder()
    pts = [skia.Point(float(x * size + i * tracking * size), float(y * size)) for i, (x, y) in enumerate(zip(xs, ys))]
    b.allocRunPos(skfont(key, size), list(g), pts)
    return b.make(), adv * size + tracking * size * max(len(g) - 1, 0)


def draw_text(canvas, text, x, y, key, size, color, a=1.0, align="left", tracking=0.0,
              halo=None, halo_w=0.0, shadow=None, shadow_blur=0.0, shadow_dy=0.0, anchor="baseline"):
    """Draw shaped text. anchor: baseline | middle (cap-height centred) | top."""
    if a <= 0.003 or not text:
        return 0.0
    blob, w = make_blob(text, key, size, tracking)
    if blob is None:
        return 0.0
    asc, desc, cap, xh = metrics(key, size)
    if align == "center":
        x -= w / 2
    elif align == "right":
        x -= w
    if anchor == "middle":
        y += cap / 2
    elif anchor == "top":
        y += cap
    if shadow:
        canvas.drawTextBlob(blob, x, y + shadow_dy, fill_paint(shadow, a * 0.55, blur=shadow_blur or size * 0.12))
    if halo and halo_w > 0:
        p = stroke_paint(halo, halo_w, a, cap="round", join="round")
        canvas.drawTextBlob(blob, x, y, p)
    canvas.drawTextBlob(blob, x, y, fill_paint(color, a))
    return w


# ---------------------------------------------------------------- rich text layout
_TOK = re.compile(r"\*[^*]+\*[^\s*]*|\n|[^\s]+")


def parse_rich(text):
    """'Two *islands* apart' -> list of (word, emphasised); a newline gives ('\\n', False)."""
    out = []
    for m in _TOK.finditer(text):
        tok = m.group(0)
        if tok == "\n":
            out.append(("\n", False))
        elif tok.startswith("*") and "*" in tok[1:] and len(tok) > 2:
            close = tok.index("*", 1)
            inner, tail = tok[1:close], tok[close + 1:]
            for part in re.split(r"(\n)", inner):
                if part == "\n":
                    out.append(("\n", False))
                else:
                    out.extend((w, True) for w in part.split())
            if tail and out and out[-1][0] != "\n":
                out[-1] = (out[-1][0] + tail, True)  # punctuation right after *emphasis* stays attached
        else:
            out.append((tok, False))
    return out


# ---------------------------------------------------------------- shapes
def rrect_path(x, y, w, h, r):
    p = skia.Path()
    p.addRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(x, y, w, h), r, r))
    return p


def panel(canvas, x, y, w, h, r, c, a=1.0, shadow=0.5, border=None, border_a=0.0):
    if a <= 0:
        return
    path = rrect_path(x, y, w, h, r)
    if shadow > 0:
        canvas.save()
        canvas.translate(0, min(h * 0.06, 10.0))
        canvas.drawPath(path, fill_paint("#000000", a * shadow, blur=max(8.0, min(h * 0.18, 28.0))))
        canvas.restore()
    canvas.drawPath(path, fill_paint(c, a))
    if border:
        canvas.drawPath(path, stroke_paint(border, 2.0, a * border_a))


def circle(canvas, x, y, r, c, a=1.0, blur=0.0):
    if a > 0 and r > 0:
        canvas.drawCircle(x, y, r, fill_paint(c, a, blur))
