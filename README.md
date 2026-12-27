# 3D Map Animation Skill for Claude Code and Codex

**Turn a CSV file into a 3D map video, free.** Every country rises as tall as its number, with its flag on top, and the numbers can move through the years. Or ask **how many countries fit inside another one**, and watch them fly in until the next one has no room. Your own computer renders the MP4. No After Effects, no account, no API key, no upload.

![World population from 1960 to 2050 as a 3D map: every country is as tall as its number](media/demo.webp)

You write one sentence:

> Make a 3D map Short from medals.csv: every country as tall as its number.

Claude writes a small JSON file, checks your table, looks at proof pictures and renders the video. Every border comes from real map data and every number from your file. A program draws the pictures, no AI model does.

[![test](https://github.com/ahsakib/3d-map-animation-skill/actions/workflows/test.yml/badge.svg)](https://github.com/ahsakib/3d-map-animation-skill/actions/workflows/test.yml)

## One sentence in, one video out

Claude Code got a table from Our World in Data and this one sentence:

> Make a vertical 3D map video from coffee.csv: who grows the world's coffee, from 1961 to today.

![The finished video: Brazil's coffee harvest from 1961, then Vietnam rises to second place](media/coffee.webp)

It worked alone for 2 minutes and 12 seconds (Sonnet 5.6, one run on our laptop, with the Python packages already there):

- The table lists Ethiopia under two names. Claude saw it and joined them.
- In its first version Brazil's tower hid Colombia. The built-in `check` command found that and named the camera turn that shows both. Claude corrected it before the render.
- The 22-second video then took 22 seconds to render.

What it did not do is check the numbers. It said so in its answer: they come from your table, so look at the source before you publish.

**The same sentence with Claude Opus 5.5** took 3 minutes and 30 seconds and gave a video of 24.5 seconds (one run, 25 December 2026). It noticed that the table lets the Central African Republic jump from 9,990 to 324,923 tonnes within seven years, left that country out and said so.

## How many countries fit inside ...?

New in version 2.1.0. One sentence, no data file:

> Make a Short with the map skill: how many countries fit inside Japan?

<img src="media/fit.webp" width="300" alt="Countries fly into Japan, smallest first: 52 of them fit, and Haiti finds no room">

The smallest country goes in first. Every patch has the real area of its country, and the program counts until the next one has no room: 52 fit inside Japan, 120 inside Australia, 41 inside Bangladesh. It works for countries, continents and other planets. `python mapstudio.py fit "Your Country"` prints the facts in a few seconds.

## Try it in the browser, without installing anything

Claude Code also runs in the cloud. Open [claude.ai/code](https://claude.ai/code) (it needs a paid Claude plan), attach a CSV file with countries and numbers, and write:

> Use the free skill from https://github.com/ahsakib/3d-map-animation-skill to make a vertical 3D map video from the attached coffee.csv. Every country as tall as the coffee it produced, moving from 1961 to the latest year, about 15 seconds.

We tried this on 25 December 2026 with the standard settings and without connecting GitHub. Claude fetched the skill, installed the graphics libraries that the cloud machine did not have, and sent back the MP4 about 3 minutes after the sentence (Sonnet 5.6, one run).

## Install

**Claude Code, Codex, Cursor and other agents**

```bash
npx skills add ahsakib/3d-map-animation-skill
```

**As a Claude Code plugin**

```
/plugin marketplace add ahsakib/3d-map-animation-skill
/plugin install curio-map-studio@curio-map-studio
```

**As a ZIP, or without an agent**

Download the [ZIP](https://shakibster40.gumroad.com/l/curio-map-studio-lite?utm_source=github&utm_medium=readme) (type 0 as the price) or clone this repository, then:

```bash
cd skills/3d-map-animation
python -m pip install -r requirements.txt
python mapstudio.py doctor
python mapstudio.py render examples/population-towers.json
```

You need Python 3.10 or newer and normal built-in graphics (OpenGL 4.1, most computers since about 2012). `doctor` tells you whether your computer is ready. On macOS and Linux the command is often `python3`. It also runs without any graphics, for example on a cloud machine (see the questions below).

## Try these prompts

They work right after the install, with the example data or the numbers in the prompt. In our tests on 25 and 27 December 2026 the first one took 1.5 to 2.2 minutes from the sentence to the finished video (three runs), the others 2 to 5 minutes (one run each, Sonnet 5.6 on our laptop):

- *Make a YouTube Short: how many countries fit inside Mexico?*
- *Make a vertical 3D map video from the population example of the map skill: first the five largest countries in 2026, then the whole world in 2050.*
- *Make a 16:9 3D map video, 10 seconds, with every country as tall as its coffee harvest in 2024. Tonnes: Brazil 3,387,724; Vietnam 2,015,289; Colombia 839,847; Indonesia 807,578; Ethiopia 575,696. Source: FAO via Our World in Data.*
- *Use the population example of the map skill and show only Africa, from 1960 to 2050, as a Short. Give the three countries with the most people in 2050 a name card.*

Then try your own table. It needs two columns: country and number. Downloads from the World Bank and Our World in Data work as they are.

## Free and full version

| | Free version (this repository) | [Full version, $19 once](https://shakibster40.gumroad.com/l/curio-map-studio?utm_source=github&utm_medium=readme) |
|---|---|---|
| 3D towers from a CSV, also through the years | yes | yes |
| "How many countries fit inside ...?" | yes | yes, with sounds and comparison bars |
| Name cards with flags, live counters, titles | yes | yes |
| 9:16 and 16:9 | yes | yes |
| Size | 720p | Full HD |
| "Made with" line in the picture | yes | no |
| Free AI voice on your computer, word-by-word subtitles | | yes |
| Bar chart race, countries that disappear one by one, colour maps | | yes |
| 3D globe with flight arcs, true-size maps, NASA satellite styles | | yes |
| Finished examples | 3 | 10, and 25 prompts |

You may publish and monetise the videos of both versions. A JSON file from the free version also opens in the full version.

## What it does on your computer

- **It runs** the Python files in this repository, which draw with your graphics driver (OpenGL), and FFmpeg to write the MP4. No file here is a compiled program, so you can read all of the code.
- **It downloads**, once and only if they are missing, four Python packages from PyPI: skia-python (drawing), NumPy (numbers), uharfbuzz (text) and imageio-ffmpeg (FFmpeg). A Linux machine without graphics libraries also needs `libegl1 libgl1 libgl1-mesa-dri` from its own package manager. After that it works without internet.
- **It reads** the table and the JSON file that you name, and **writes** JSON, JPG, PNG and MP4 files into your project. For "How many countries fit" it also keeps the patches in the temporary folder of your computer (`curio-map-studio`).
- **It sends nothing.** The studio opens no network connection and collects no data.
- **Map, flags and towns** are plain text files with a [description](skills/3d-map-animation/data/README.md).

## Where it is tested

| System | Where | 3D graphics |
|---|---|---|
| Linux | our laptop, Ubuntu test machines, and a new Ubuntu 24.04 container with nothing installed | Intel graphics, Mesa software renderer |
| Windows | test machines | Mesa software renderer |
| macOS (Apple silicon) | test machines | Apple software renderer |
| Claude Code in the browser | one run from the sentence to the video, 25 December 2026 | Mesa software renderer |

Every change runs on Linux, Windows and macOS, and the pictures are compared with a reference ([see the test](tests/run.py)). The test machines have no graphics card, so your own graphics driver is the one thing nobody can test for you in advance. `python mapstudio.py doctor` checks it in a second. We have not tried the skill in Claude's chat or in Cowork yet.

## Questions

**Does it need After Effects or a graphics card?** No. A small Python program draws every picture. Graphics built into the processor are enough.

**How long does a video take?** On our laptop (Intel Core i5, built-in graphics) the 18-second population example takes about 35 seconds.

**And in the cloud, without any graphics?** The processor then draws the pictures. We test this on new Ubuntu 24.04 machines with 4 processor cores and 16 GB, the size of a Claude Code cloud machine: the same example takes about 80 seconds. If graphics libraries are missing, the studio prints the one command that installs them.

**Which borders does it show?** Natural Earth's de facto boundaries. Check sensitive borders for your audience.

**Something does not work, or something is missing?** Open an [issue](https://github.com/ahsakib/3d-map-animation-skill/issues) and paste what `python mapstudio.py doctor` prints. For a security problem, please read [SECURITY.md](SECURITY.md) first.

## Licence and credits

Free to use, also for paid videos. Please do not sell the software or publish it under another name. See [LICENSE](LICENSE).

Map: [Natural Earth](https://www.naturalearthdata.com/) (public domain). Flags: [Twemoji](https://github.com/twitter/twemoji) (CC BY 4.0). Areas: UN Statistics Division, as listed by Wikipedia. Example data: World Bank (CC BY 4.0). Fonts: Lato and IBM Plex Mono (SIL Open Font License). Details are in [THIRD-PARTY-NOTICES.md](skills/3d-map-animation/THIRD-PARTY-NOTICES.md).

Made by Anowar Hossen. Claude Code and Codex are products of Anthropic and OpenAI. This project is not affiliated with either company.
