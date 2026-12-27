"""Frame compositor, stills, contact sheets and MP4 encoding."""
import math
import multiprocessing as mp
import os
import subprocess
import time

import numpy as np
import skia

from . import gfx
from .scene import Spec
from .lite import ffmpeg_exe, limit


class Ctx:
    def __init__(self, canvas, view, spec, t, world=None):
        self.c = canvas
        self.world = world
        self.view = view
        self.spec = spec
        self.st = spec.style
        self.t = t
        self.W, self.H = spec.W, spec.H


def _color(c, a=1.0):
    return gfx.col4(c, a).toColor()


def world_look(style):
    """The colours of the 3D world as numbers for the renderer."""
    w = style["world3d"]
    look = {k: gfx.rgb(w[k]) for k in ("sea", "deep", "land", "air")}
    look["sky"] = [gfx.rgb(c) for c in w["sky"]]
    look["border"], look["border_width"] = (*gfx.rgb(w["border"][0]), w["border"][1]), w["border"][2]
    look.update({k: w[k] for k in ("stars", "grid", "bloom")})
    return look


def lin_shader(x0, y0, x1, y1, stops):
    cols = [_color(c, a) for c, a, _ in stops]
    pos = [p for _, _, p in stops]
    return skia.GradientShader.MakeLinear([skia.Point(x0, y0), skia.Point(x1, y1)], cols, pos)


def rad_shader(cx, cy, r, stops):
    cols = [_color(c, a) for c, a, _ in stops]
    pos = [p for _, _, p in stops]
    return skia.GradientShader.MakeRadial(skia.Point(cx, cy), max(r, 1e-3), cols, pos)


def shader_paint(sh):
    p = skia.Paint(AntiAlias=True)
    p.setShader(sh)
    return p


class Renderer:
    def __init__(self, spec, scale=1.0):
        self.spec = spec
        self.scale = scale = limit(spec, scale)
        self.w = int(round(spec.W * scale)) // 2 * 2
        self.h = int(round(spec.H * scale)) // 2 * 2
        info = skia.ImageInfo.Make(self.w, self.h, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        self.surface = skia.Surface.MakeRaster(info)
        self._bg = self._plain = None
        self._overlay = None
        self._gl = None     # OpenGL renderer, created by the first 3D scene
        self.world = None   # state of the countries in the current frame of a 3D scene
        self.grain = []
        if spec.style.get("grain", 0) > 0:
            rng = np.random.default_rng(11)
            for _ in range(4):
                n = rng.normal(128, 38, (spec.H // 2, spec.W // 2)).clip(0, 255).astype(np.uint8)
                rgba = np.dstack([n, n, n, np.full_like(n, 255)])
                self.grain.append(skia.Image.fromarray(np.ascontiguousarray(rgba), colorType=skia.kRGBA_8888_ColorType))

    # ------------------------------------------------------------ cached static layers
    def _raster(self, w, h, draw):
        surf = skia.Surface.MakeRaster(skia.ImageInfo.Make(w, h, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType))
        cv = surf.getCanvas()
        cv.clear(skia.ColorTRANSPARENT)
        draw(cv)
        return surf.makeImageSnapshot()

    def bg_image(self):
        if self._bg is None:
            st, W, H = self.spec.style, self.spec.W, self.spec.H
            bg = st["bg"]
            self._bg = self._raster(W, H, lambda cv: cv.drawPaint(
                shader_paint(lin_shader(0, 0, 0, H, [(bg[0], 1, 0), (bg[1], 1, 1)]))))
        return self._bg

    def plain_image(self):
        """The background of a scene without a map: the colours of the sea, lighter in the middle."""
        if self._plain is None:
            st, W, H = self.spec.style, self.spec.W, self.spec.H
            top, low = st.get("plain", st["ocean"])

            def draw(cv):
                cv.drawPaint(shader_paint(lin_shader(0, 0, 0, H, [(top, 1, 0), (low, 1, 1)])))
                cv.drawPaint(shader_paint(rad_shader(W / 2, H * 0.44, 0.62 * max(W, H), [
                    ("#ffffff", 0.16, 0.0), ("#ffffff", 0.05, 0.5), ("#ffffff", 0.0, 1.0)])))
            self._plain = self._raster(W, H, draw)
        return self._plain

    def overlay_image(self):
        """Top/bottom scrims and the vignette, merged into one layer."""
        if self._overlay is None:
            st, W, H = self.spec.style, self.spec.W, self.spec.H

            def draw(cv):
                top, bot = st.get("scrim", [0.5, 0.55])
                col = st.get("scrim_color", "#000000")
                if top:
                    cv.drawRect(skia.Rect.MakeWH(W, H * 0.4), shader_paint(lin_shader(0, 0, 0, H * 0.4, [
                        (col, top, 0.0), (col, top * 0.55, 0.45), (col, 0.0, 1.0)])))
                if bot:
                    cv.drawRect(skia.Rect.MakeXYWH(0, H * 0.6, W, H * 0.4), shader_paint(lin_shader(0, H * 0.6, 0, H, [
                        (col, 0.0, 0.0), (col, bot * 0.6, 0.55), (col, bot, 1.0)])))
                vg = st.get("vignette", 0)
                if vg:
                    r = math.hypot(W / 2, H / 2)
                    cv.drawPaint(shader_paint(rad_shader(W / 2, H / 2, r, [
                        ("#000000", 0.0, 0.0), ("#000000", 0.0, 0.5), ("#000000", vg * 0.5, 0.8), ("#000000", vg, 1.0)])))
            self._overlay = self._raster(W, H, draw)
        return self._overlay

    # ------------------------------------------------------------ frame
    def render(self, t, frame_index=0):
        spec = self.spec
        c = self.surface.getCanvas()
        c.save()
        c.scale(self.w / spec.W, self.h / spec.H)
        c.clear(skia.ColorBLACK)
        cams = spec.camera_at(t)
        view = None
        for st, a in cams:
            view = spec.make_view(st)
            if a < 0.999:
                c.saveLayerAlpha(None, int(round(255 * max(a, 0.0))))
            self.draw_map(c, view, t)
            if a < 0.999:
                c.restore()
        ctx = Ctx(c, view, spec, t, self.world)
        if view.kind != "plain":  # there the texts have the background for themselves
            c.drawImage(self.overlay_image(), 0, 0)
        for el in spec.elements:
            if el.layer == "ui" and el.works_in(view.kind) and el.t0 <= t <= el.t1:
                a = el.alpha(t)
                if a > 0.002:
                    el.draw(ctx, t, a)
        self.post(c, frame_index)
        for el in spec.elements:
            if el.layer == "top" and el.t0 <= t <= el.t1:
                a = el.alpha(t)
                if a > 0.002:
                    el.draw(ctx, t, a)
        c.restore()
        return self.surface.toarray()

    def draw_world(self, c, view, t):
        """The picture of a 3D scene, drawn with OpenGL at the output size."""
        from .elements3d import world_at
        from .world3d import WorldRenderer
        if self._gl is None:
            self._gl = WorldRenderer(self.w, self.h)
        world = world_at(self.spec, t, view)
        view.heights = world.height
        look = world_look(self.spec.style)
        if not self.spec.layers.get("borders"):
            look["border"] = (*look["border"][:3], 0.0)
        pixels = self._gl.render(view, world, look)
        image = skia.Image.fromarray(pixels, colorType=skia.kRGBA_8888_ColorType)
        c.drawImageRect(image, skia.Rect.MakeWH(self.spec.W, self.spec.H), skia.SamplingOptions(skia.FilterMode.kLinear))
        return world

    def draw_map(self, c, view, t):
        spec = self.spec
        self.world = self.draw_world(c, view, t) if view.kind == "3d" else None
        ctx = Ctx(c, view, spec, t, self.world)
        if view.kind == "plain":
            c.drawImage(self.plain_image(), 0, 0)
            return
        for layer in ("area", "line"):
            for el in spec.elements:
                if el.layer == layer and el.works_in(view.kind) and el.t0 <= t <= el.t1:
                    a = el.alpha(t)
                    if a > 0.002:
                        el.draw(ctx, t, a)
        for el in spec.elements:
            if el.layer == "marker" and el.works_in(view.kind) and el.t0 <= t <= el.t1:
                a = el.alpha(t)
                if a > 0.002:
                    el.draw(ctx, t, a)

    # ------------------------------------------------------------ finishing
    def scrims(self, c):
        st, W, H = self.spec.style, self.spec.W, self.spec.H
        top, bot = st.get("scrim", [0.5, 0.55])
        col = st.get("scrim_color", "#000000")
        if top:
            c.drawRect(skia.Rect.MakeWH(W, H * 0.4), shader_paint(lin_shader(0, 0, 0, H * 0.4, [
                (col, top, 0.0), (col, top * 0.55, 0.45), (col, 0.0, 1.0)])))
        if bot:
            c.drawRect(skia.Rect.MakeXYWH(0, H * 0.6, W, H * 0.4), shader_paint(lin_shader(0, H * 0.6, 0, H, [
                (col, 0.0, 0.0), (col, bot * 0.6, 0.55), (col, bot, 1.0)])))

    def post(self, c, frame_index):
        st, W, H = self.spec.style, self.spec.W, self.spec.H
        if self.grain:
            g = self.grain[frame_index % len(self.grain)]
            p = skia.Paint(Alphaf=st["grain"])
            p.setBlendMode(skia.BlendMode.kOverlay)
            c.drawImageRect(g, skia.Rect.MakeWH(W, H), skia.SamplingOptions(skia.FilterMode.kNearest), p)


# ---------------------------------------------------------------- outputs
def save_png(arr, path):
    img = skia.Image.fromarray(np.ascontiguousarray(arr), colorType=skia.kRGBA_8888_ColorType)
    fmt = skia.kJPEG if str(path).lower().endswith((".jpg", ".jpeg")) else skia.kPNG
    img.save(str(path), fmt, 92) if fmt == skia.kJPEG else img.save(str(path), fmt)


def still(spec, t, out, scale=1.0):
    r = Renderer(spec, scale)
    arr = r.render(t, int(t * spec.fps))
    save_png(arr, out)
    return out


def contact_sheet(spec, out, times=None, n=12, cols=4, scale=0.3):
    r = Renderer(spec, scale)
    if not times:
        times = [spec.duration * (i + 0.5) / n for i in range(n)]
    tiles = [r.render(t, int(t * spec.fps)).copy() for t in times]
    th, tw = tiles[0].shape[:2]
    rows = math.ceil(len(tiles) / cols)
    gap, lab = 12, 34
    sheet = np.full((rows * (th + gap + lab) + gap, cols * (tw + gap) + gap, 4), 24, np.uint8)
    sheet[:, :, 3] = 255
    for i, tile in enumerate(tiles):
        rr, cc = divmod(i, cols)
        y = gap + rr * (th + gap + lab) + lab
        x = gap + cc * (tw + gap)
        sheet[y:y + th, x:x + tw] = tile
    img = skia.Image.fromarray(np.ascontiguousarray(sheet), colorType=skia.kRGBA_8888_ColorType)
    surf = skia.Surface.MakeRaster(skia.ImageInfo.Make(sheet.shape[1], sheet.shape[0], skia.kRGBA_8888_ColorType,
                                                       skia.kPremul_AlphaType))
    cv = surf.getCanvas()
    cv.drawImage(img, 0, 0)
    for i, t in enumerate(times):
        rr, cc = divmod(i, cols)
        gfx.draw_text(cv, f"{t:5.2f}s", gap + cc * (tw + gap) + 4, gap + rr * (th + gap + lab) + 26, "mono", 22,
                      "#ffffff", 0.9)
    save_png(surf.toarray(), out)
    return out


_R = None


def _init(data, base_dir, scale, voice_dir=None):
    global _R
    _R = Renderer(Spec(data, base_dir, voice_dir), scale)


def _work(i):
    return _R.render(i / _R.spec.fps, i).tobytes()


def render_video(spec, out, workers=None, scale=1.0, t_from=0.0, t_to=None, crf=18, preset="medium",
                 log=print):
    fps, scale = spec.fps, limit(spec, scale)
    t_to = spec.duration if t_to is None else min(t_to, spec.duration)
    n0, n1 = int(round(t_from * fps)), int(round(t_to * fps))
    w = int(round(spec.W * scale)) // 2 * 2
    h = int(round(spec.H * scale)) // 2 * 2
    dur = (n1 - n0) / fps
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
           "-r", f"{fps:g}", "-i", "-"]
    cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += ["-map", "0:v", "-map", "1:a", "-t", f"{dur:.3f}",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    workers = workers or max(1, min(4, (os.cpu_count() or 2) - 1))
    t_start = time.time()
    last = 0.0
    try:
        if workers == 1:
            r = Renderer(spec, scale)
            frames = (r.render(i / fps, i).tobytes() for i in range(n0, n1))
            pool = None
        else:
            ctx = mp.get_context("spawn")  # fork can deadlock inside BLAS/fontconfig; spawn is safe everywhere
            pool = ctx.Pool(workers, initializer=_init, initargs=(spec.data, str(spec.base_dir), scale, spec.voice_dir))
            frames = pool.imap(_work, range(n0, n1), chunksize=2)
        for k, buf in enumerate(frames, 1):
            proc.stdin.write(buf)
            now = time.time()
            if now - last > 3 or k == n1 - n0:
                last = now
                rate = k / max(now - t_start, 1e-6)
                log(f"  frame {k}/{n1 - n0}  {rate:.1f} fps  eta {max(n1 - n0 - k, 0) / max(rate, 1e-6):.0f}s")
        if pool:
            pool.close()
            pool.join()
    finally:
        proc.stdin.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed with exit code {code}")
    return out, time.time() - t_start
