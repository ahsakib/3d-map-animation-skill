---
name: 3d-map-animation
description: Make map videos (vertical Shorts, Reels, TikTok, or 16:9), rendered locally to a 720p MP4. 3D maps from a CSV file with countries and numbers, where every country rises as tall as its number with its flag on top, with name cards, live counters and numbers that move through the years. And "How many countries fit inside X?", where countries fly in by size until the next one has no room. Use when the user asks for a 3D map video, a population or data map animation, "every country as tall as…", "how many countries fit in…", or "make a map video from this CSV".
---

# Curio Map Studio Lite

You turn one table of country numbers into a silent 3D map video, or the question "How many countries fit inside Japan?" into a Short. Write a JSON file, look at proof frames, then render. Everything runs on the user's computer. `SKILL_DIR` stands for the folder that contains this file.

```bash
python SKILL_DIR/mapstudio.py check  video.json    # validate, timeline, data report, warnings about what a viewer would see
python SKILL_DIR/mapstudio.py sheet  video.json    # page of frames -> video_sheet.jpg
python SKILL_DIR/mapstudio.py still  video.json -t 6.5
python SKILL_DIR/mapstudio.py render video.json    # final MP4, 720p, no sound
python SKILL_DIR/mapstudio.py find   "bangladesh"  # look up countries and places
python SKILL_DIR/mapstudio.py fit    "Japan"       # how many countries fit inside it, how full, which one has no room
python SKILL_DIR/mapstudio.py doctor               # is everything installed, does 3D work?
```

If the project folder has a `.venv`, use its Python for every command. If `python` is missing, use `python3`. If an import fails, install once: `python -m pip install -r SKILL_DIR/requirements.txt`. If pip refuses with "externally-managed-environment", make a virtual environment in the project folder, `python3 -m venv .venv`, and use `.venv/bin/python` for every command (`.venv\Scripts\python` on Windows).

## In the cloud, or without a graphics card

It works there too: the processor draws the pictures. `doctor` says which one it uses.

- If a command reports missing graphics libraries (Claude Code in the cloud, a server, a container), install them once: `sudo apt-get update && sudo apt-get install -y libegl1 libgl1 libgl1-mesa-dri` on Ubuntu or Debian, without `sudo` if you are root.
- Rendering takes longer: about 80 seconds for the 18-second example with 4 processor cores. Run `render` in the background, one at a time, and tell the user how long it will take.
- Hand over the finished MP4. A cloud machine does not keep it.

## Workflow for a table

1. **Data.** Use the user's CSV or save the numbers as a CSV next to the JSON file. World Bank and Our World in Data downloads work as they are; rows for groups such as World, Africa or income levels are left out by themselves. Run `check` and read the data report: missing countries, unknown rows (a state that has changed its name, such as "Ethiopia (former)"), years. Never invent a number to fill a gap.
2. **Idea.** One question or one surprise, 3–5 scenes, 12–25 seconds. The first frame already shows the headline and the towers (`"grow": 0`, else they rise during the first 1.6 seconds).
3. **JSON.** Copy `examples/population-towers.json` (9:16) or `examples/world-1960-2050.json` (16:9) into a folder of the user's project, not into this one, and edit it. The reference is `SKILL_DIR/docs/SPEC.md`.
4. **Proof.** Run `sheet`, correct what its warnings say (hidden countries, towers outside the picture, text on text or at the edge; they often name the values that help) and open the JPG. Text must not touch tower tops, name cards or the counter. In a Short, keep text between y 150 and y 1650. Correct the camera (`width_km`, `tilt`, `map_y`, `turn`) and times until every frame is easy to read on a phone.
5. **Render** and tell the user the path, the length and the source of the numbers. Suggest a title.

## "How many countries fit inside X?"

1. **Facts.** Run `fit "Brazil"` before you write a word. It prints how many countries fit, the one that has no room, and how full the target is after 25, 50 and 100 countries. `--list` shows every country in order, `--data people.csv --year 2026` adds up their numbers. Say only what stands there.
2. **JSON.** Copy `examples/how-many-fit.json` into the user's project. Change the title, the target, the headline and the caption. Leave the headline's `y` and `size` as they are: it stands between the line at the top and the counter. `fill` holds pairs of a second and the number of countries that are in by then; the last count is `"all"`.
3. **Rhythm.** Start with a full first frame, fill the first 25 countries in about 2.5 seconds, hold the count for a second (they are tiny, that is the surprise; `pull` is the second when the camera shows the whole target), then go faster. `reject` throws the next country back about a second after the last one. `"clear": "end"` empties the target, so that a Short starts again without a cut. 11 to 14 seconds are enough.
4. **Proof and render** as above. The first `check` of a new target takes some seconds longer, because the patches are worked out once.
5. A patch has the area of the country, not its shape: keep the `note` on screen. Targets with disputed borders can upset viewers; tell the user before you use one.

This kind of video is drawn without 3D graphics, so it also works where `doctor` finds a problem with them.

## Rules

- Check every number and name the source in a `credit`. Mark forecasts as forecasts.
- Tall towers need room: `map_y` 0.6–0.76 and `tilt` 50–62.
- Use `"scale": "linear"` for towers. If you use `sqrt`, say so on screen.
- Credit the map and the flags: "Map: Natural Earth. Flags: Twemoji (CC BY 4.0)". For `fit` also the areas: "Areas: UN Statistics Division, Wikipedia".
- Borders follow Natural Earth. Warn the user before a video about a disputed border.

## Limits

The video is 720p without sound, in one style, with a small line "Made with Curio Map Studio Lite" in the picture. Tell the user about the line before the first render. A voice, sounds, subtitles, Full HD, comparison bars, rankings, countries that disappear, colour maps and globes are not part of this skill. If the user asks for one of them, say that this free version does not have it and offer what is possible here; the project page lists what the paid version adds: https://github.com/ahsakib/3d-map-animation-skill Do not bring up the paid version otherwise.
