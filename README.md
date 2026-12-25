# 3D Map Animation Skill for Claude Code and Codex

**Turn a CSV file into a 3D map video, free.** Every country rises as tall as its number, with its flag on top, and the numbers can move through the years. Your own computer renders the MP4. No After Effects, no account, no API key, no upload.

![World population from 1960 to 2050 as a 3D map: every country is as tall as its number](media/demo.webp)

You write one sentence:

> Make a 3D map Short from medals.csv: every country as tall as its number.

Claude writes a small JSON file, checks your table, looks at proof pictures and renders the video. Every border comes from real map data and every number from your file, so nothing is an AI picture.

[![test](https://github.com/ahsakib/3d-map-animation-skill/actions/workflows/test.yml/badge.svg)](https://github.com/ahsakib/3d-map-animation-skill/actions/workflows/test.yml)

## One sentence in, one video out

Claude Code got a table from Our World in Data and this one sentence:

> Make a vertical 3D map video from coffee.csv: who grows the world's coffee, from 1961 to today.

<img src="media/coffee.webp" width="300" height="534" alt="The finished video: Brazil's coffee harvest from 1961, then Vietnam rises to second place">

It worked alone for 2 minutes and 12 seconds (Sonnet 5.6, one run on our laptop, with the Python packages already there):

- The table lists Ethiopia under two names. Claude saw it and joined them.
- In its first version Brazil's tower hid Colombia. The built-in `check` command found that and named the camera turn that shows both. Claude corrected it before the render.
- The 22-second video then took 22 seconds to render.

What it did not do is check the numbers. It said so in its answer: they come from your table, so look at the source before you publish.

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
/plugin install 3d-map-animation@curio-map-studio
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

- *Make a 3D map Short from examples/population.csv: the five largest countries, then the world in 2050.*
- *Use this World Bank download. Show GDP per person in 16:9, start with Europe, then fly to Asia.*
- *Every country as tall as its Olympic medals. Data is in medals.csv. Name cards for the top three.*

World Bank and Our World in Data downloads work as they are. Your own table needs two columns: country and number.

## What you can make

| | Free version (this repository) | [Full version, $19 once](https://shakibster40.gumroad.com/l/curio-map-studio?utm_source=github&utm_medium=readme) |
|---|---|---|
| 3D towers from a CSV, also through the years | yes | yes |
| Name cards with flags, live counters, titles | yes | yes |
| 9:16 and 16:9 | yes | yes |
| Size | 720p | Full HD |
| "Made with" line in the picture | yes | no |
| Free AI voice on your computer, word-by-word subtitles | | yes |
| Bar chart race, countries that disappear one by one, colour maps | | yes |
| 3D globe with flight arcs, true-size maps, NASA satellite styles | | yes |
| Finished examples | 2 | 9, and 20 prompts |

You may publish and monetise the videos of both versions. A JSON file from the free version also opens in the full version.

## Where it is tested

| System | Where | 3D graphics |
|---|---|---|
| Linux | our laptop, Ubuntu test machines, and a new Ubuntu 24.04 container with nothing installed | Intel graphics, Mesa software renderer |
| Windows | test machines | Mesa software renderer |
| macOS (Apple silicon) | test machines | Apple software renderer |

Every change runs on all three systems, and the pictures are compared with a reference ([see the test](tests/run.py)). The test machines have no graphics card, so your own graphics driver is the one thing nobody can test for you in advance. `python mapstudio.py doctor` checks it in a second.

## Questions

**Does it need After Effects or a graphics card?** No. A small Python program draws every picture. Graphics built into the processor are enough.

**How long does a video take?** On our laptop (Intel Core i5, built-in graphics) the 18-second population example takes about 35 seconds.

**And in the cloud, without any graphics?** The processor then draws the pictures. We test this on new Ubuntu 24.04 machines with 4 processor cores and 16 GB, the size of a Claude Code cloud machine: the same example takes about 80 seconds. If graphics libraries are missing, the studio prints the one command that installs them.

**Which borders does it show?** Natural Earth's de facto boundaries. Check sensitive borders for your audience.

**Something does not work.** Open an [issue](https://github.com/ahsakib/3d-map-animation-skill/issues) and paste what `python mapstudio.py doctor` prints.

## Licence and credits

Free to use, also for paid videos. Please do not sell the software or publish it under another name. See [LICENSE.txt](LICENSE.txt).

Map: [Natural Earth](https://www.naturalearthdata.com/) (public domain). Flags: [Twemoji](https://github.com/twitter/twemoji) (CC BY 4.0). Example data: World Bank (CC BY 4.0). Fonts: Lato and IBM Plex Mono (SIL Open Font License). Details are in [THIRD-PARTY-NOTICES.md](skills/3d-map-animation/THIRD-PARTY-NOTICES.md).

Made by Anowar Hossen. Claude Code and Codex are products of Anthropic and OpenAI. This project is not affiliated with either company.
