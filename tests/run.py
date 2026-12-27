"""Test the skill on this computer: python tests/run.py

Runs the commands that a user runs, then compares the pictures with the ones in tests/reference (made on Linux with an
Intel graphics chip). Everything it writes goes to tests/out.
"""
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import skia

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent / "skills" / "3d-map-animation"
OUT = HERE / "out"
failed = []
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def studio(*args, ok=True):
    """Run mapstudio.py like a user does and return what it prints."""
    t = time.time()
    p = subprocess.run([sys.executable, str(SKILL / "mapstudio.py"), *map(str, args)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=OUT, timeout=300)
    text = p.stdout + p.stderr
    print(f"\n$ mapstudio.py {' '.join(map(str, args))}   [{time.time() - t:.1f}s, exit {p.returncode}]\n{text.strip()}", flush=True)
    check(f"{args[0]} ends with {'success' if ok else 'an error message'}", (p.returncode == 0) == ok and "Traceback" not in text)
    return text


def check(what, good):
    print(("PASS  " if good else "FAIL  ") + what)
    if not good:
        failed.append(what)


def pixels(path):
    return skia.Image.open(str(path)).toarray(colorType=skia.kRGBA_8888_ColorType)[:, :, :3].astype(int)


def same_picture(path, reference, limit=3.0, parts=1.5):
    if not path.exists():
        return check(f"{path.name} exists", False)
    a, b = pixels(path), pixels(reference)
    if a.shape != b.shape:
        return check(f"{path.name} has the size {b.shape}, not {a.shape}", False)
    d = np.abs(a - b)
    mean, other = d.mean(), (d.max(axis=2) > 48).mean() * 100
    check(f"{path.name} looks like {reference.name}: mean difference {mean:.2f} of 255, {other:.2f}% of the pixels clearly "
          "different", mean < limit and other < parts)


def fit_file(target):
    path = OUT / f"fit-{target}.json"
    path.write_text(json.dumps({"title": target, "style": "vivid", "scenes": [{"duration": 9, "camera": {"projection": "plain"}}],
                                "overlays": [{"type": "fit", "target": target}]}), encoding="utf-8")
    return path


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    check("doctor finds no problem", "everything works" in studio("doctor"))
    check("find knows Bangladesh", "Bangladesh" in studio("find", "bangladesh"))

    examples = SKILL / "examples"
    for name, spec, extra in (("portrait", "population-towers.json", ("-n", 8, "--cols", 8)),
                              ("landscape", "world-1960-2050.json", ("-n", 6, "--cols", 3))):
        text = studio("check", examples / spec)
        check(f"{spec}: all 194 countries read, no warnings", "194 countries" in text and text.strip().endswith("OK"))
        studio("sheet", examples / spec, "-o", OUT / f"{name}.jpg", "--scale", 0.25, *extra)
        same_picture(OUT / f"{name}.jpg", HERE / "reference" / f"{name}.jpg")

    # "How many countries fit inside ...?": the facts, the picture, and every patch as large as its country
    text = studio("check", examples / "how-many-fit.json")
    check("52 countries fit inside Japan, no warnings", "52 of 194 countries fit" in text and "true share of the area" in text and text.strip().endswith("OK"))
    studio("sheet", examples / "how-many-fit.json", "-o", OUT / "fit.jpg", "--scale", 0.25, "-n", 8, "--cols", 8)
    same_picture(OUT / "fit.jpg", HERE / "reference" / "fit.jpg")
    text = studio("fit", "Bangladesh", "--data", examples / "population.csv", "--year", 2026, "--list")
    check("the facts for Bangladesh", all(x in text for x in ("41 of 194 countries fit", "90.5% full", "Timor-Leste", "178 million", "no room")))
    check("Malaysia lies on both sides of a sea and still gets the right patches", "true share of the area" in studio("check", fit_file("Malaysia")))
    studio("fit", "Atlantis", ok=False)

    # a user's own table: spaces and accents in the folder name, files saved by Notepad with a byte order mark
    mine = OUT / "My vidéo project"
    mine.mkdir()
    (mine / "medals.csv").write_text("Country;Medals\r\nTürkiye;8\r\nUnited States;126\r\nIndia;6\r\nAtlantis;3\r\n", encoding="utf-8-sig")
    video = {"title": "Medals", "style": "vivid", "fps": 10, "scenes": [
        {"duration": 2, "camera": {"projection": "3d", "center": [20, 25], "width_km": 21500, "tilt": 50, "map_y": 0.63},
         "elements": [{"type": "tag", "country": "Türkiye", "sub": "{value} medals"}]}],
        "overlays": [{"type": "towers", "data": "medals.csv"}, {"type": "headline", "text": "Türkiye and *São Tomé*", "y": 150}]}
    (mine / "medals.json").write_text(json.dumps(video, ensure_ascii=False), encoding="utf-8-sig")
    text = studio("check", mine / "medals.json")
    check("own table: three countries found, Atlantis reported", "3 countries" in text and "Atlantis" in text)
    check("accents arrive unbroken", "São Tomé" in studio("find", "são tomé"))
    studio("still", mine / "medals.json", "-t", 1.5, "-o", OUT / "own-table.png")
    text = studio("render", mine / "medals.json", "--workers", 2)
    mp4 = mine / "medals.mp4"
    check("the MP4 is there", mp4.exists() and mp4.stat().st_size > 30_000)

    # the film shows the same picture as the still
    sys.path.insert(0, str(SKILL))
    from cms.lite import ffmpeg_exe
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", "1.5", "-i", str(mp4), "-frames:v", "1", str(OUT / "frame.png")])
    studio("still", mine / "medals.json", "-t", 1.5, "-o", OUT / "still-720p.png")
    same_picture(OUT / "frame.png", OUT / "still-720p.png")

    # stop a video with moving years anywhere: the number on screen is the one that the table has for the year on screen
    from cms.render import Renderer
    from cms.scene import Spec
    from cms.world3d import countries
    film, nigeria, wrong = Renderer(Spec.load(examples / "world-1960-2050.json"), 0.1), countries().index["NG"], []
    for t in np.linspace(1.0, 8.0, 29):
        film.render(t, 0)
        world = film.world
        year, said = world.text("{year}"), world.text("{value}", nigeria)
        if said != world.source.write(world.source.table.at(int(year))[nigeria]):
            wrong.append(f"{year}: {said}")
    check("moving years: every number on screen belongs to the year on screen" + "".join(f", not {x}" for x in wrong[:3]), not wrong)

    # the check sees what a viewer would see: a country behind a tower, text on text
    def warnings(name, camera, *elements):
        film = {"style": "vivid", "scenes": [{"duration": 3, "camera": {"projection": "3d", "center": [85, 24], "tilt": 60, "map_y": 0.75, **camera},
                                              "elements": [{"type": "towers", "data": str(examples / "population.csv"), "year": 2026}, *elements]}]}
        (mine / f"{name}.json").write_text(json.dumps(film), encoding="utf-8")
        return [line for line in studio("check", mine / f"{name}.json").splitlines() if line.startswith("warning:")]

    nepal = {"type": "tag", "country": "Nepal", "sub": "{value}"}
    found = warnings("hidden", {"width_km": 9000, "center": [84, 27]}, nepal)
    check("check: India's tower hides Nepal", any("the tower of India hides Nepal" in x for x in found))
    south, cards = {"width_km": 14000, "center": [-60, -5]}, [{"type": "tag", "country": x} for x in ("Venezuela", "Argentina")]
    better = re.search(r"tower of Brazil hides Venezuela.+With (.+) in the camera of scene 0", " ".join(warnings("behind", south, *cards)))
    better = json.loads("{" + better.group(1) + "}") if better else {}
    check(f"with the camera that check names ({better}) Venezuela is visible", better and not warnings("shown", {**south, **better}, *cards))
    found = warnings("edge", {"width_km": 24000}, {"type": "counter", "text": "{total} people on Earth", "y": 300, "size": 110})
    check("check: a text reaches the edge", len(found) == 1 and "reaches the edge" in found[0])
    found = warnings("texts", {"width_km": 24000}, {"type": "headline", "text": "Two texts", "y": 300}, {"type": "counter", "text": "{year}", "y": 420})
    check("check: two texts lie on top of each other", len(found) == 1 and "on top of each other" in found[0])

    # towers for one continent: the total on screen is the sum of its countries; without growing they stand at once
    from cms.data3d import country_set
    towers = {"type": "towers", "data": str(examples / "population.csv"), "year": 2026, "only": "continent:Africa", "grow": 0}
    film = Renderer(Spec({"style": "vivid", "scenes": [{"duration": 2, "camera": {"projection": "3d", "fit": "continent:Africa"}, "elements": [towers]}]}, mine), 0.1)
    film.render(0, 0)
    world, africa = film.world, country_set("continent:Africa")
    people = np.nansum(world.source.table.at(2026)[africa])
    check(f"Africa alone: {world.text('{total}')} people", world.text("{total}") == world.source.write(people) and 1.5e9 < people < 1.7e9)
    check("the towers stand in the first frame", world.height[countries().index["NG"]] == world.height.max() > 0.5)

    # two-letter codes: IS and ST are Iceland and São Tomé, not short for "Islands" and "Saint"
    from cms.data3d import country_index
    from cms.world3d import countries
    wrong = [m["code"] for i, m in enumerate(countries().meta) if country_index(m["code"]) != i]
    check("every two-letter code finds its own country" + "".join(f", not {x}" for x in wrong[:5]), not wrong)

    # the main land rises, its far islands stay on the ground: no needles in the sea around Hawaii
    pacific = {"style": "vivid", "size": [1280, 720], "scenes": [
        {"duration": 3, "camera": {"projection": "3d", "center": [-150, 25], "width_km": 9000, "tilt": 55, "map_y": 0.75},
         "elements": [{"type": "towers", "data": str(examples / "population.csv"), "year": 2026, "only": ["United States"], "grow": 0.5}]}]}
    (mine / "pacific.json").write_text(json.dumps(pacific), encoding="utf-8")
    film = Renderer(Spec.load(mine / "pacific.json"), 1)
    picture = film.render(2, 0).astype(int)
    view = film.spec.make_view(film.spec.camera_at(2)[-1][0])
    view.heights = film.world.height
    height = {name: view.ground(*place)[1] for name, place in (("Kansas", (-98.4, 38.5)), ("Honolulu", (-157.9, 21.45)), ("Hilo", (-155.3, 19.6)))}
    check(f"heights of three places: {', '.join(f'{k} {v:.3f}' for k, v in height.items())}",
          height["Kansas"] > 0.5 and max(height["Honolulu"], height["Hilo"]) < 0.01)
    x, y, _ = view.point(-155.5, 19.6)
    red = (picture[: int(y) - 40, int(x) - 120: int(x) + 120, 0] > picture[: int(y) - 40, int(x) - 120: int(x) + 120, 2]).mean()
    check(f"nothing stands in the sea above Hawaii ({red:.2%} of the pixels are red)", red < 0.01)

    # mistakes end with a clear message, not with a Python traceback
    for name, change in (("wrong-style", {"style": "neon"}), ("paid-style", {"style": "night"}), ("no-scenes", {"scenes": []})):
        (mine / f"{name}.json").write_text(json.dumps({**video, **change}), encoding="utf-8")
        studio("check", mine / f"{name}.json", ok=False)

    print(f"\n{len(failed)} test(s) failed" + "".join(f"\n  {x}" for x in failed) if failed else "\nall tests passed")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
