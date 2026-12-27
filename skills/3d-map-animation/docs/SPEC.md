# JSON reference (Lite)

```json
{
  "title": "Every country as tall as its population",
  "style": "vivid",
  "size": [1080, 1920],
  "scenes": [
    {"duration": 4, "camera": {"projection": "3d", "center": [70, 20], "width_km": 21500, "tilt": 50, "map_y": 0.63}},
    {"duration": 4, "camera": {"center": [93, 30], "width_km": 15000, "tilt": 62, "map_y": 0.76},
     "elements": [{"type": "tag", "country": "India", "sub": "{value} people", "start": 1.0}]}
  ],
  "overlays": [
    {"type": "towers", "data": "population.csv", "year": 2026, "format": "words"},
    {"type": "headline", "text": "Every country as tall\nas its *population*", "y": 150, "size": 92}
  ]
}
```

Always write `"style": "vivid"` and, in the first camera, `"projection": "3d"` (or `"plain"`, a background without a map, for `fit`). This version knows only these two.

**File:** `title`, `size` (`[1080, 1920]` or `[1920, 1080]`; positions use these numbers and the video is written in 720p), `fps` 30, `scenes`, `overlays` (elements for the whole video, their times count from the start of the video), `places` (`{"Name": [lon, lat]}`), `layers` (`flags`, `borders`, `territories`, `antarctica`: true or false).

**Scene:** `duration` in seconds, `camera`, `elements` (their times count from the start of the scene), `transition` (`fly`, `cut` or `fade`).

**Camera** (missing keys keep the value of the scene before):

| Key | Default | Meaning |
|---|---|---|
| `center` | | `[lon, lat]`, longitude first, or the name of a place or country |
| `width_km` | whole world | 35,000 shows the whole map, 14,000–20,000 a continent, 3,000–5,000 a few countries |
| `fit` | | instead of center and width: countries or `"continent:Africa"` |
| `tilt` | 48 | 0 looks straight down, 85 looks along the ground. 40–62 is good for towers. |
| `map_y` | 0.52 | where the ground sits in the frame, 0 top, 1 bottom. Tall towers need 0.6–0.76. |
| `turn`, `orbit` | 0 | direction of the camera in degrees; movement around the point in degrees per second |
| `offset` | | moves the picture: `[0.15, 0]` puts the subject 15% to the right |

**Every element:** `start`, `end` (seconds), `fade_in`, `fade_out`.

**towers:** `data`*, `column`, `where` (`{"Sex": "Female"}`), `year` (`2026`, or pairs that move through time: `[[0, 1960], [6, 2026]]`), `height` (of the tallest tower in Earth radii; 1.6 in portrait, 0.9 in landscape), `scale` linear|sqrt, `max`, `only` (list of countries or `"continent:Africa"`; `{total}` and `{rank}` then count only these), `grow` 1.6 (seconds until the towers stand; 0 shows them in the first frame), `stagger` 0, `format` short|words|plain (`1.48B`, `1.48 billion`, `1,476,625,576`), `prefix`, `suffix`, `decimals`. Small islands far from the main land (Hawaii, the Galápagos, Réunion) stay on the ground.

**tag:** a name card with the flag on a pole. `country`* (one or a list), `text` `"{name}"`, `sub` (`"{value} people"`), `size` 46, `dx` 0, `dy` −110.

**counter:** big live text. `text`* (`"{year}"`, `"{total}"`), `sub`, `x`, `y` 420, `size` 200, `align` center|left, `color`; `change` (a year after which `change_color` and `change_sub` apply, for example to mark forecasts).

**headline, caption:** `text`* with `*emphasis*` and `\n`, `y`, `size`, `width`, `align`. **credit:** small source line, `text`*, `y`, `size`; long texts wrap and `\n` starts a new line.

**fit:** countries fly into a country, smallest first, until the next one has no room. Each becomes a patch with its flag and the true share of the area (the tiniest are enlarged until they can be seen). Use it in `overlays` with the camera `{"projection": "plain"}`; see `examples/how-many-fit.json`.

| Key | Default | Meaning |
|---|---|---|
| `target`* | | a country, `"continent:Africa"`, a list of countries, or `{"name": "Mars", "km2": 144371392}` (a disc) |
| `countries` | `"all"` | who wants to go in: `"continent:Europe"` or a list also work |
| `order` | `smallest` | `smallest`, `biggest` or `list` (as written) |
| `fill` | by itself | pairs of a second and the number of countries that are in by then: `[[0.9, 0], [3.4, 25], [8.2, "all"]]` |
| `reject` | 0.9 s after the last one | the second when the next country is thrown back, `false` for never |
| `cover` | 0.7 | until then the target wears its own flag |
| `pull` | by itself | the second from which the camera shows the whole target again |
| `clear` | | the second when all flags leave; `"end"` lets a Short start again without a cut |
| `from` | `south` | where the filling starts: `south`, `north`, `east`, `west` or two of them (`"south west"`) |
| `note` | | small text under the waiting line: `"each patch = real area"` |
| `zoom`, `count`, `of`, `line`, `labels` | 8, true | how close the camera goes to the first countries; the counter, "of 195", the waiting line, the names |

With `"size": [1920, 1080]` the map stands on the right and the counter on the left. Put the headline above the counter: `"align": "left", "y": 80, "width": 640, "size": 76`, and the credit at `y` 1066. Areas are the total areas of the UN Statistics Division as listed by Wikipedia (`data/areas.csv`).

Live fields: `{year}` and `{total}` everywhere, plus `{name}`, `{value}` and `{rank}` in tags. The numbers on screen are always those of the year on screen, so every one of them is in your table. Colours: `gold`, `coral`, `teal`, `lime`, `sky`, `rose`, `violet`, `white`, `red`, `blue`, `green`, `orange` or `"#rrggbb"`.

## Data files

A CSV or TSV next to your JSON file. These layouts work without preparation:

- one number per country: `Country,Population` (pick one of several columns with `"column": "GDP"`)
- one column per year: `Country,1960,1970,1980` (World Bank downloads, title lines included)
- one row per country and year: `Entity,Code,Year,Value` (Our World in Data downloads)

Countries are matched by name or ISO code. Numbers such as `1,234`, `$1.2 billion` and `12%` are read. `mapstudio.py check` prints what was found. Read that list before you render.
