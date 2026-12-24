"""Spec loading, name lookup, validation, timeline and camera motion."""
import json
import math
import re
from pathlib import Path

import numpy as np

from . import geo
from .gfx import ease_in_out, smooth
from .styles import get_style
from .lite import Narration, SAY, VoiceError, folder_of, full, limit


class SpecError(Exception):
    pass


def as_list(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) and not _is_ll(v) else [v]


def _is_ll(v):
    return (isinstance(v, (list, tuple)) and len(v) == 2
            and all(isinstance(x, (int, float)) for x in v))


# ---------------------------------------------------------------- names
class Names:
    """Resolve countries, first-level regions and places to geometry or coordinates."""

    def __init__(self, custom=None):
        self.custom = {}
        for k, v in (custom or {}).items():
            if not _is_ll(v):
                raise SpecError(f"places.{k}: expected [lon, lat]")
            self.custom[k.lower()] = (float(v[0]), float(v[1]))
        self._places = None
        self._cidx = {}
        self._aidx = None

    # countries -------------------------------------------------------
    def country_index(self, lod, key):
        if lod not in self._cidx:
            idx = {}
            meta = geo.dataset(f"countries_{lod}").meta
            for i, m in enumerate(meta):
                for f in ("name", "name_long", "admin", "id", "iso3", "iso2"):
                    v = m.get(f)
                    if v and str(v) not in ("-99", "-1"):
                        idx.setdefault(str(v).lower(), i)
            self._cidx[lod] = idx
        return self._cidx[lod].get(str(key).lower())

    def country(self, key, prefer=("50m", "110m", "10m")):
        """-> (lod, feature index) for the first level of detail that has it."""
        for name in (key, self.country_code(key)):
            for lod in prefer if name else ():
                i = self.country_index(lod, name)
                if i is not None:
                    return lod, i
        return None

    @staticmethod
    def country_code(key):
        """'Türkiye', 'UK' or 'Ivory Coast' -> TR, GB or CI: the same spellings that data files may use."""
        from .data3d import country_index
        from .world3d import countries
        i = country_index(key)
        return None if i is None else countries().meta[i]["code"]

    def countries_in(self, continent):
        """ISO ids of every country on a continent (from the 50m layer, which carries the continent field)."""
        want = str(continent).lower()
        return [m["id"] for m in geo.dataset("countries_50m").meta if str(m.get("continent", "")).lower() == want]

    def country_meta(self, key):
        hit = self.country(key)
        if not hit:
            return None
        return geo.dataset(f"countries_{hit[0]}").meta[hit[1]]

    # places ----------------------------------------------------------
    def _load_places(self):
        if self._places is None:
            self._places = {}
            for p in json.load(open(geo.DATA / "places.json", encoding="utf-8")):
                for k in {p["name"].lower(), p["ascii"].lower(),
                          f"{p['name']}, {p['country_name']}".lower(), f"{p['ascii']}, {p['country']}".lower()}:
                    self._places.setdefault(k, []).append(p)
            for v in self._places.values():
                v.sort(key=lambda p: -p["pop"])
        return self._places

    def place(self, key):
        hits = self._load_places().get(str(key).lower())
        return hits[0] if hits else None

    def point(self, ref):
        """[lon, lat] | custom place | place | country | region -> (lon, lat)."""
        if _is_ll(ref):
            return float(ref[0]), float(ref[1])
        if isinstance(ref, dict) and "lon" in ref:
            return float(ref["lon"]), float(ref["lat"])
        if not isinstance(ref, str):
            raise SpecError(f"cannot read location {ref!r}")
        k = ref.lower()
        if k in self.custom:
            return self.custom[k]
        p = self.place(ref)
        if p:
            return p["lon"], p["lat"]
        m = self.country_meta(ref)
        if m:
            return tuple(m["label"])
        raise SpecError(f"unknown place '{ref}'. Add it under \"places\" as [lon, lat] or run: python mapstudio.py find \"{ref}\"")

    def country_points(self, key):
        hit = self.country(key, prefer=("110m", "50m", "10m"))
        if not hit:
            raise SpecError(f"unknown country '{key}'")
        ds = geo.dataset(f"countries_{hit[0]}")
        rings = ds.rings_of[hit[1]]
        pts = np.vstack([ds.ring_ll(r) for r in rings])
        return pts[:: max(1, len(pts) // 400)]

    def search(self, q, limit=25):
        q, code = q.lower(), self.country_code(q)
        out = []
        for lod in ("10m",):
            for m in geo.dataset(f"countries_{lod}").meta:
                if q in m["name"].lower() or q in (m.get("name_long") or "").lower() or q == m["id"].lower() \
                        or code and code == m.get("iso2") and m["id"] == m.get("iso3"):
                    out.append(("country", m["name"], m["id"], m["label"]))
        seen = set()
        for k, v in self._load_places().items():
            if q in k:
                for p in v:
                    key = (p["name"], p["country"])
                    if key not in seen:
                        seen.add(key)
                        out.append(("place", f"{p['name']}, {p['country_name']}", f"pop {p['pop']:,}", [p["lon"], p["lat"]]))
        return out[:limit]


# ---------------------------------------------------------------- scenes
class Scene:
    def __init__(self, index, start, data, narration):
        self.index = index
        self.start = start
        self.data = data
        self.line = narration.line(data)  # what is said in this scene, if anything
        self.lead, gap = float(narration.settings["lead"]), float(narration.settings["gap"])
        self.duration = float(data.get("duration", 0.0 if self.line else 4.0))
        if self.line:  # a scene is never shorter than its line
            self.duration = max(self.duration, self.lead + self.line.seconds + float(data.get("gap", gap)))
        if self.duration <= 0:
            raise SpecError(f"scenes[{index}].duration must be > 0")
        self.end = start + self.duration
        self.elements = []


CAM_DEFAULTS = {"drift": 0.045, "spin": 0.0, "bearing": 0.0, "map_y": 0.52, "padding": 0.16}
CAM_3D = {"map": {"tilt": 48.0, "turn": 0.0}, "globe": {"tilt": 22.0, "turn": 0.0}}


class Spec:
    def __init__(self, data, base_dir=".", voice_dir=None):
        from .elements import make_element  # late import (elements imports scene helpers)
        from . import elements3d  # noqa: F401  (registers the 3D elements)
        if any(s.get("say") or s.get("audio") for s in data.get("scenes") or []):
            raise SpecError(SAY)
        self.data = data
        self.base_dir = Path(base_dir)
        self.voice_dir = voice_dir
        narration = Narration(data, voice_dir, base_dir)
        size = data.get("size", [1080, 1920])
        self.W, self.H = int(size[0]), int(size[1])
        self.fps = float(data.get("fps", 30))
        self.title = data.get("title", "Untitled")
        try:
            self.style = get_style(data.get("style", "vivid"), data.get("style_overrides"))
        except ValueError as e:
            raise SpecError(str(e))
        self.names = Names(data.get("places"))
        self.lod = data.get("lod", "auto")
        self.layers = {"borders": True, "coast": True, "graticule": False, "admin1": False, "lakes": True}
        self.layers.update(data.get("layers", {}))
        self.warnings = []
        self.tables = {}  # data files of 3D scenes, read once
        raw = data.get("scenes")
        if not raw:
            raise SpecError("spec needs a non-empty \"scenes\" list")
        self.scenes = []
        t = 0.0
        for i, sd in enumerate(raw):
            sc = Scene(i, t, sd, narration)
            self.scenes.append(sc)
            t = sc.end
        self.duration = t
        self._resolve_cameras()
        self.elements = []
        for sc in self.scenes:
            for j, ed in enumerate(sc.data.get("elements", [])):
                el = make_element(ed, sc, self, f"scenes[{sc.index}].elements[{j}]")
                sc.elements.append(el)
                self.elements.append(el)
        for j, ed in enumerate(data.get("overlays", [])):
            self.elements.append(make_element(ed, None, self, f"overlays[{j}]"))
        self.elements.append(make_element({"type": "made_with"}, None, self, "made_with"))
        order = {"world": -1, "area": 0, "line": 1, "marker": 2, "ui": 3, "top": 4}
        self.elements.sort(key=lambda e: order[e.layer])

    @classmethod
    def load(cls, path):
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))  # Notepad and PowerShell may add a BOM
        except json.JSONDecodeError as e:
            raise SpecError(f"{path}: invalid JSON at line {e.lineno}, column {e.colno}: {e.msg}")
        return cls(data, path.parent, folder_of(path))

    def spoken(self, text, scene):
        """"@word", "@word#2" (second time) or "@word+0.3" -> the second of the video in which the word is spoken."""
        m = re.fullmatch(r"@(.+?)(?:#(\d+))?\s*([+-]\s*\d*\.?\d+)?", text.strip())
        if not m:
            raise SpecError(f"cannot read the time {text!r}. Use seconds, \"@word\" or \"@word+0.3\"")
        word, nth, shift = m.group(1), int(m.group(2) or 1), float((m.group(3) or "0").replace(" ", ""))
        lines = [sc for sc in ([scene] if scene else self.scenes) if sc.line]
        for sc in lines:
            try:
                return sc.start + sc.lead + sc.line.moment(word, nth) + shift
            except VoiceError as e:
                error = str(e)
        raise SpecError(error if lines else f"{text!r} needs a \"say\" line in the scene")

    # camera ----------------------------------------------------------
    def _cam_state(self, cam, prev):
        kind = cam.get("projection", "3d")
        if kind in ("globe", "flat"):
            raise SpecError(full("A 2D map or satellite globe"))
        if kind != "3d":
            raise SpecError(f"camera.projection must be '3d', not {kind!r}")
        return self._cam_3d(cam, prev)

    def _fit_points(self, cam, solid=False):
        """Outline points of everything listed under "fit". solid: the main part of each country of the 3D world."""
        pts = []
        for ref in as_list(cam["fit"]):
            if isinstance(ref, str) and ref.lower() not in self.names.custom and not self.names.place(ref) \
                    and (solid or self.names.country(ref)):
                if solid:
                    from .data3d import country_set
                    from .world3d import countries
                    try:
                        pts += [countries().main_points(i) for i in country_set(ref)]
                    except ValueError as e:
                        raise SpecError(f"camera.fit: {e}")
                else:
                    pts.append(self.names.country_points(ref))
            else:
                pts.append(np.array([self.names.point(ref)]))
        return np.vstack(pts)

    def _cam_3d(self, cam, prev):
        """Camera state of a 3D scene: x, y is the point looked at on the flat map, lon, lat on the globe."""
        from .world3d import EARTH_KM, MAP_WIDTH, equal_earth
        surface = cam.get("surface", prev["surface"] if prev else "map")
        if surface not in CAM_3D:
            raise SpecError(f"camera.surface must be 'map' or 'globe', not {surface!r}")
        if surface == "globe":
            raise SpecError(full("The 3D globe"))
        same = prev if prev and prev["surface"] == surface else None
        st = {**CAM_DEFAULTS, **CAM_3D[surface], "orbit": 0.0, "kind": "3d", "surface": surface}
        st.update({k: prev[k] for k in ("map_y",) if prev})
        st.update({k: same[k] for k in ("tilt", "turn") if same})
        st.update({k: float(cam[k]) for k in (*CAM_DEFAULTS, "tilt", "turn", "orbit") if k in cam})
        if not 0 <= st["tilt"] <= 85:
            raise SpecError("camera.tilt must be between 0 (straight down) and 85 (almost along the ground)")
        lon, lat = (same["lon"], same["lat"]) if same else (10.0, 15.0)
        xy, w = None, same["w"] if same else None
        if "fit" in cam:
            pts, frame_h = self._fit_points(cam, solid=True), cam.get("frame_h", 0.5)
            if surface == "globe":
                lon, lat, w = geo.fit_view(pts, self.W, self.H, "globe", st["padding"], frame_h)
            else:
                flat = equal_earth(pts[:, 0], pts[:, 1])
                low, high = flat.min(0), flat.max(0)
                xy, size = (low + high) / 2, high - low
                size[1] *= math.cos(st["tilt"] * geo.DEG)  # the ground looks shorter from the side
                w = max(size[0], size[1] * self.W / (self.H * frame_h)) / (1 - st["padding"]) * EARTH_KM
                lon, lat = pts.mean(0)
            if len(pts) == 1:
                w = 600.0
        elif "center" in cam:
            lon, lat = self.names.point(cam["center"])
        elif same:
            xy = np.array([same["x"], same["y"]])
        if "width_km" in cam:
            w = float(cam["width_km"])
        elif w is None:
            w = geo.globe_width_km(self.W, 0.86) if surface == "globe" else MAP_WIDTH * EARTH_KM * 1.02
        x, y = equal_earth(lon, lat) if xy is None else xy
        if "offset" in cam:  # nudge the centre in screen fractions [dx, dy] of the frame width
            dx, dy = (float(v) * w for v in cam["offset"])
            x, y = x - dx / EARTH_KM, y + dy / EARTH_KM
            lon, lat = lon - dx / (111.2 * max(math.cos(lat * geo.DEG), 0.05)), lat + dy / 111.2
        st.update(lon=float(lon), lat=float(lat), x=float(x), y=float(y), w=float(w))
        return st

    def _resolve_cameras(self):
        prev = None
        for sc in self.scenes:
            cam = sc.data.get("camera", {})
            sc.cam = self._cam_state(cam, prev)
            sc.transition = cam.get("transition", "fly" if prev else "none")
            if sc.index == 0 and "from" in cam:
                sc.from_cam = self._cam_state(cam["from"], None)
                sc.transition = cam.get("transition", "fly")
            else:
                sc.from_cam = prev
            if sc.from_cam is None:
                sc.transition = "none"
            if sc.from_cam and self._look(sc.from_cam) != self._look(sc.cam) and sc.transition == "fly":
                sc.transition = "fade"
            if sc.transition not in ("fly", "fade", "cut", "none"):
                raise SpecError(f"scenes[{sc.index}].camera.transition must be fly, fade or cut")
            if sc.transition in ("cut", "none"):
                td = 0.0
            elif "transition_duration" in cam:
                td = float(cam["transition_duration"])
            elif sc.transition == "fade":
                td = 1.0
            else:
                a, b = sc.from_cam, sc.cam
                d = geo.gc_km((a["lon"], a["lat"]), (b["lon"], b["lat"]))
                ratio = abs(math.log(max(a["w"], 1) / max(b["w"], 1)))
                td = 1.3 + 0.32 * ratio + 0.5 * math.log1p(d / min(a["w"], b["w"]))
                td = min(max(td, 1.4), 3.4)
            sc.td = min(td, sc.duration * 0.85)
            sc.hold = max(sc.duration - sc.td, 1e-6)
            sc.cam_end = self._hold_state(sc, 1.0)
            prev = sc.cam_end

    @staticmethod
    def _look(cam):
        """The camera flies between scenes that show the same kind of world, otherwise it fades."""
        return cam["kind"], cam.get("surface")

    def _hold_state(self, sc, u):
        c = dict(sc.cam)
        e = ease_in_out(u) if sc.hold > 0 else 0.0
        if c["drift"]:
            c["w"] = c["w"] * (1.0 - c["drift"]) ** e
        if c["spin"]:
            c["lon"] = c["lon"] + c["spin"] * sc.hold * e
        if c.get("orbit"):
            c["turn"] = c["turn"] + c["orbit"] * sc.hold * e
        return c

    def scene_at(self, t):
        for sc in self.scenes:
            if t < sc.end:
                return sc
        return self.scenes[-1]

    def camera_at(self, t):
        """-> list of (camera state, alpha); two entries during a cross-fade."""
        sc = self.scene_at(t)
        tau = t - sc.start
        if sc.td > 0 and tau < sc.td:
            s = tau / sc.td
            a, b = sc.from_cam, sc.cam
            if sc.transition == "fade":
                return [(a, 1.0), (b, smooth(s))]
            if b["kind"] == "3d":
                return [(self._fly_3d(a, b, ease_in_out(s)), 1.0)]
            f = geo.fly_path((a["lon"], a["lat"]), a["w"], (b["lon"], b["lat"]), b["w"],
                             wmax=geo.globe_width_km(self.W, 0.45) if b["kind"] == "globe" else None)
            e = ease_in_out(s)
            lon, lat, w = f(e)
            st = dict(b)
            st.update(lon=lon, lat=lat, w=w,
                      map_y=a["map_y"] + (b["map_y"] - a["map_y"]) * e,
                      bearing=a["bearing"] + (b["bearing"] - a["bearing"]) * e)
            return [(st, 1.0)]
        return [(self._hold_state(sc, (tau - sc.td) / sc.hold), 1.0)]

    def _fly_3d(self, a, b, e):
        """Between two 3D cameras. The flight rises when the places are far apart compared with the zoom."""
        st = dict(b)
        for k in ("tilt", "map_y", "x", "y"):
            st[k] = a[k] + (b[k] - a[k]) * e
        st["turn"] = a["turn"] + ((b["turn"] - a["turn"] + 180) % 360 - 180) * e
        if b["surface"] == "globe":
            fly = geo.fly_path((a["lon"], a["lat"]), a["w"], (b["lon"], b["lat"]), b["w"],
                               wmax=geo.globe_width_km(self.W, 0.45))
            st["lon"], st["lat"], st["w"] = fly(e)
        else:
            far = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) * geo.R_EARTH / min(a["w"], b["w"])
            rise = 0.55 * math.log1p(max(0.0, far - 0.4)) * math.sin(math.pi * e)
            st["w"] = math.exp(math.log(a["w"]) * (1 - e) + math.log(b["w"]) * e + rise)
        return st

    def make_view(self, st):
        if st["kind"] == "3d":
            from .world3d import View3D
            return View3D(st, self.W, self.H)
        R = geo.width_to_R(st["w"], self.W, st["lat"], st["kind"])
        return geo.View(st["kind"], st["lon"], st["lat"], R, self.W, self.H, st["map_y"], st["bearing"])

    # checks ----------------------------------------------------------
    def report(self):
        w, h = (int(round(v * limit(self, 1))) // 2 * 2 for v in (self.W, self.H))
        lines = [f"{self.title}: {len(self.scenes)} scenes, {self.duration:.1f} s, {self.W}x{self.H} canvas, {w}x{h} MP4 @ {self.fps:g} fps, style {self.style['name']}"]
        for sc in self.scenes:
            lines.append(f"  scene {sc.index}: {sc.start:5.1f}-{sc.end:5.1f} s  {sc.cam['kind']:5s} "
                         f"centre {sc.cam['lon']:.2f},{sc.cam['lat']:.2f} width {sc.cam['w']:.0f} km  "
                         f"{sc.transition} {sc.td:.1f}s  elements {len(sc.elements)}")
        said = [sc.line for sc in self.scenes if sc.line]
        if said:
            todo = sum(x.path is None for x in said)
            lines.append(f"  narration: {len(said)} lines, {sum(x.seconds for x in said):.1f} s"
                         + (f" ({todo} not spoken yet, so the timing is estimated: run mapstudio.py voice)" if todo else ""))
        return "\n".join(lines)
