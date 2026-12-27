"""Built-in visual styles. A spec can override any key with "style_overrides"."""
import copy

from .lite import full

BASE_ACCENTS = {
    "gold": "#ffd84a", "coral": "#ff7f5e", "teal": "#5ef2d6", "lime": "#d7ff6e",
    "sky": "#7cc6ff", "rose": "#ff6b9e", "violet": "#b49cff", "white": "#fffbef", "red": "#ff5a4f",
    "blue": "#4f9dff", "green": "#4fd88a", "orange": "#ffa23f",
}

STYLES = {"vivid": {'bg': ['#040914', '#071026'],
     'ocean': ['#1b4d86', '#0a1f45'],
     'plain': ['#2a5fd6', '#0c2266'],
     'land': '#3f76b5',
     'land_shadow': [0.0, 5.0, 10.0, 0.5],
     'lakes': '#164277',
     'coast_glow': ['#3d86d8', 0.5, 14],
     'coast': ['#cfe4ff', 0.5, 1.3],
     'borders': ['#ffffff', 0.42, 1.25],
     'admin1': ['#ffffff', 0.2, 1.0],
     'graticule': ['#ffffff', 0.05, 1.0, 15],
     'raster': None,
     'atmosphere': ['#5aa9ff', 0.3, 0.09],
     'limb': 0.5,
     'sheen': 0.06,
     'text': '#ffffff',
     'text_dim': '#c3d2ea',
     'halo': '#070b1e',
     'panel': '#070b1e',
     'panel_alpha': 0.74,
     'accent': 'gold',
     'accents': {'gold': '#ffd140'},
     'fonts': {'head': 'black', 'em': 'black', 'body': 'black', 'label': 'black', 'mono': 'mono'},
     'outline': 0.16,
     'vignette': 0.3,
     'grain': 0.0,
     'scrim': [0.35, 0.35],
     'world3d': {'sky': ['#050d21', '#050d21'],
                 'sea': '#215c9e',
                 'deep': '#0f2957',
                 'land': '#4f86c6',
                 'border': ['#ffffff', 0.5, 1.2],
                 'air': '#4d94ff',
                 'stars': 1.0,
                 'grid': 0.05,
                 'bloom': 0.28,
                 'dim': '#121a33',
                 'ramp': ['#1d3f78', '#3fb0ff', '#ffd140', '#ff5a4f']}}}


def get_style(name, overrides=None):
    if name not in STYLES:
        if name in ("atlas", "earth", "night", "paper"):
            raise ValueError(full(f"The style '{name}'"))
        raise ValueError(f"unknown style '{name}'. Choose one of: {', '.join(STYLES)}")
    st = copy.deepcopy(STYLES[name])
    acc = dict(BASE_ACCENTS)
    acc.update(st.get("accents", {}))
    st["accents"] = acc
    for k, v in (overrides or {}).items():
        if k == "accents":
            st["accents"].update(v)
        elif k in ("fonts", "world3d"):
            st[k].update(v)
        else:
            st[k] = v
    st["name"] = name
    return st


def accent(st, c):
    """Resolve an accent name ('gold') or a hex colour."""
    if c is None:
        c = st["accent"]
    if isinstance(c, str) and c.startswith("#"):
        return c
    return st["accents"].get(c, st["accents"].get(st["accent"]))
