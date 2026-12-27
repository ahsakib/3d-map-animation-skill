# The map data

Everything in this folder is plain text, so you can open and check every file.

| File | What is in it |
|---|---|
| `world3d.json` | 240 countries and territories: code, name, area, centre, position of the flag, colour of the walls |
| `borders-fine-*.json` | their borders and coasts. `medium` and `coarse` have fewer points and are used when the camera is far away |
| `triangles-*.json` | the same areas cut into triangles for the graphics driver |
| `flags-*.json` | the flags: colour (red, green, blue, opacity) and SVG path of every shape |
| `countries_*.json` | names, codes, label position, population and area from Natural Earth |
| `places-*.csv` | 7,342 towns with position and population |
| `areas.csv` | total area of 198 countries and territories in km², for "How many countries fit inside ...?" |

One line holds one country. In `borders` and `triangles`, every number is the difference from the one before. That keeps the files small.

- `points`: longitude and latitude in steps of 0.00001 degrees. `[-7131973,1186191,-3584,-1215]` is a point at 71.31973° west and 11.86191° north, and a second one 0.03584° further west and 0.01215° further south.
- `rings`: the closed border lines of a country, each with the number of its first point, how many points it has, and 1 if it is a hole (Lesotho inside South Africa).
- `lines`: the points that the thin border line on top uses. It is missing when the line uses all of them.
- `triangles`: three point numbers for every triangle.

Sources: Natural Earth (public domain) and Twemoji (CC BY 4.0). Areas: United Nations Statistics Division, as listed by Wikipedia. See `THIRD-PARTY-NOTICES.md`.
