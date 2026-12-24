"""Command line: python -m cms <command> ..."""
import argparse
import sys
import time
from pathlib import Path


def _load(path):
    from .scene import Spec, SpecError
    try:
        spec = Spec.load(path)
    except FileNotFoundError:
        sys.exit(f"spec not found: {path}")
    except SpecError as e:
        sys.exit(f"spec error: {e}")
    return spec


def cmd_check(a):
    spec = _load(a.spec)
    print(spec.report())
    warn = []
    for el in spec.elements:
        if el.kind in ("headline", "caption", "tag"):  # reading speed
            n = el.words()
            shown = el.t1 - el.t0
            if n and shown > 0 and n / shown > 3.0:
                warn.append(f"{el.where}: {n} words on screen for {shown:.1f}s (over 3 words/s, hard to read)")
    for sc in spec.scenes:
        if sc.duration < 1.5:
            warn.append(f"scenes[{sc.index}]: {sc.duration:.1f}s is very short")
    if spec.data.get("style") != "vivid" or (spec.data["scenes"][0].get("camera") or {}).get("projection") != "3d":
        warn.append('write "style": "vivid" at the top and "projection": "3d" in the first camera, so that the file looks '
                    'the same in the full version')
    for table in spec.tables.values():
        print("\n".join(table.report()))
    if spec.duration > 180 and spec.H > spec.W:
        warn.append(f"total {spec.duration:.1f}s is longer than 3 minutes, the limit for YouTube Shorts")
    from .proof import look
    warn += look(spec)
    for w in warn:
        print("warning:", w)
    print("OK" if not warn else f"OK with {len(warn)} warning(s)")


def cmd_still(a):
    from .render import still
    spec = _load(a.spec)
    out = a.out or str(Path(a.spec).with_suffix("")) + f"_{a.time:.2f}s.png"
    t0 = time.time()
    still(spec, a.time, out, a.scale)
    print(f"wrote {out} in {time.time() - t0:.2f}s")


def cmd_sheet(a):
    from .render import contact_sheet
    spec = _load(a.spec)
    out = a.out or str(Path(a.spec).with_suffix("")) + "_sheet.jpg"
    times = [float(x) for x in a.times.split(",")] if a.times else None
    t0 = time.time()
    contact_sheet(spec, out, times, a.n, a.cols, a.scale)
    print(f"wrote {out} in {time.time() - t0:.1f}s")
    from .proof import look
    for w in look(spec):
        print("warning:", w)


def cmd_render(a):
    from .render import render_video
    spec = _load(a.spec)
    out = a.out or str(Path(a.spec).with_suffix(".mp4"))
    scale = 0.5 if a.preview else a.scale
    print(spec.report())
    path, secs = render_video(spec, out, workers=a.workers, scale=scale, t_from=a.start, t_to=a.end,
                              crf=a.crf, preset=a.preset)
    t_end = min(a.end, spec.duration) if a.end is not None else spec.duration
    length = max(t_end - (a.start or 0.0), 0.0)
    print(f"wrote {path} ({length:.1f}s video) in {secs:.0f}s")


def cmd_find(a):
    from .scene import Names
    hits = Names().search(a.query, a.limit)
    if not hits:
        print("no match. Add the place yourself under \"places\": {\"Name\": [lon, lat]}")
    for kind, name, key, ll in hits:
        print(f"{kind:8s} {name:40s} {key:28s} [{ll[0]:.4f}, {ll[1]:.4f}]")


def cmd_doctor(a):
    """Show whether this computer has everything the kit needs."""
    import platform
    import skia
    from . import __version__, gl
    from .lite import ffmpeg_exe
    print(f"studio   Curio Map Studio Lite {__version__}")
    print(f"python   {platform.python_version()} on {platform.system()} {platform.release()}")
    print(f"skia     {skia.__version__}")
    problems = 0
    try:
        print(f"ffmpeg   {ffmpeg_exe()}")
    except RuntimeError as e:
        problems += 1
        print(f"ffmpeg   PROBLEM: {e}")
    try:
        g = gl.init()
        slow = any(x in g["renderer"].lower() for x in ("llvmpipe", "softpipe", "swrast", "gdi generic"))
        print(f"3D       OpenGL {g['version']} on {g['renderer']} ({g['backend']})"
              + ("  works, but without a graphics driver it is slow" if slow else "  ready"))
    except (gl.GLError, OSError, AttributeError) as e:
        problems += 1
        print(f"3D       PROBLEM: {e}")
    print("everything works" if not problems else f"{problems} problem(s)")


def main(argv=None):
    p = argparse.ArgumentParser(prog="cms", description="Curio Map Studio Lite: 3D map videos from a CSV file")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check", help="validate a spec and print its timeline")
    s.add_argument("spec")
    s.set_defaults(f=cmd_check)
    s = sub.add_parser("still", help="render one frame to PNG")
    s.add_argument("spec")
    s.add_argument("-t", "--time", type=float, default=1.0)
    s.add_argument("-o", "--out")
    s.add_argument("--scale", type=float, default=1.0)
    s.set_defaults(f=cmd_still)
    s = sub.add_parser("sheet", help="render a contact sheet of frames for review")
    s.add_argument("spec")
    s.add_argument("-o", "--out")
    s.add_argument("-n", type=int, default=12)
    s.add_argument("--cols", type=int, default=6)
    s.add_argument("--times", help="comma separated seconds, e.g. 0.5,2,4.5")
    s.add_argument("--scale", type=float, default=0.3)
    s.set_defaults(f=cmd_sheet)
    s = sub.add_parser("render", help="render the MP4")
    s.add_argument("spec")
    s.add_argument("-o", "--out")
    s.add_argument("--workers", type=int)
    s.add_argument("--preview", action="store_true", help="half resolution, for a quick look")
    s.add_argument("--scale", type=float, default=1.0)
    s.add_argument("--start", type=float, default=0.0)
    s.add_argument("--end", type=float)
    s.add_argument("--crf", type=int, default=18)
    s.add_argument("--preset", default="medium")
    s.set_defaults(f=cmd_render)
    s = sub.add_parser("find", help="search countries and places")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=25)
    s.set_defaults(f=cmd_find)
    s = sub.add_parser("doctor", help="check this computer: Python packages, ffmpeg, 3D graphics")
    s.set_defaults(f=cmd_doctor)
    a = p.parse_args(argv)
    from .gl import GLError
    from .lite import ABOUT
    try:
        a.f(a)
        if a.cmd == "render":
            print(ABOUT)
    except GLError as e:
        sys.exit(f"3D graphics: {e}\nRun \"mapstudio.py doctor\" for details.")


if __name__ == "__main__":
    main()
