"""Country numbers for the 3D scenes: reads almost any country table and matches its rows to countries.

Layouts that work without any preparation (CSV, or TSV):
  country,value              one number per country (extra columns are fine, pick one with "column")
  country,1960,1961,...      one column per year, such as a World Bank download with its title lines
  country,code,year,value    one row per country and year, such as an Our World in Data download
"""
import csv
import functools
import io
import re
import unicodedata

import numpy as np

from . import maps
from .world3d import countries

# names used by the World Bank, the UN, Our World in Data and Wikipedia that differ from the map's names
ALIASES = {
    "AE": "united arab emirates|uae", "AG": "antigua and barbuda", "AX": "aland", "BA": "bosnia and herzegovina|bosnia herzegovina",
    "BL": "saint barthelemy", "BN": "brunei|brunei darussalam", "BO": "bolivia plurinational state of",
    "BQ": "caribbean netherlands", "BS": "bahamas the|the bahamas", "CC": "cocos keeling islands",
    "CD": "congo democratic republic|democratic republic of the congo|democratic republic of congo|congo kinshasa|"
          "congo democratic republic of the|dr congo|drc|zaire",
    "CG": "congo|congo republic|republic of the congo|congo brazzaville|republic of congo",
    "CI": "ivory coast|cote d ivoire|cote divoire", "CV": "cape verde|cabo verde", "CW": "curacao",
    "CZ": "czechia|czech republic", "EG": "egypt arab republic", "EH": "western sahara",
    "FK": "falkland islands|falkland islands malvinas", "FM": "micronesia fed sts|micronesia federated states of|"
          "federated states of micronesia|micronesia country|micronesia", "FO": "faroe islands|faeroe islands",
    "GB": "uk|great britain|britain|united kingdom of great britain and northern ireland", "GM": "gambia|gambia the",
    "GQ": "equatorial guinea", "GW": "guinea bissau", "HK": "hong kong|hong kong sar china|china hong kong sar|hong kong china",
    "IR": "iran islamic republic|iran islamic republic of", "KG": "kyrgyzstan|kyrgyz republic",
    "KN": "saint kitts and nevis", "KP": "north korea|korea democratic peoples republic|democratic peoples republic of korea|"
          "korea north|dprk|korea democratic peoples republic of",
    "KR": "south korea|korea|korea republic|republic of korea|korea south|korea republic of", "LA": "laos|lao pdr|lao peoples democratic republic",
    "LC": "saint lucia", "MD": "moldova|republic of moldova|moldova republic of", "MF": "saint martin|saint martin french part",
    "MK": "north macedonia|macedonia|macedonia fyr|the former yugoslav republic of macedonia", "MM": "myanmar|burma",
    "MO": "macao|macau|macao sar china|china macao sar|macao china", "NL": "netherlands|holland|netherlands kingdom of the|kingdom of the netherlands",
    "PS": "palestine|west bank and gaza|state of palestine|palestinian territories|occupied palestinian territory|palestine state of",
    "RU": "russia|russian federation", "SK": "slovakia|slovak republic", "ST": "sao tome and principe", "SX": "sint maarten|sint maarten dutch part",
    "SY": "syria|syrian arab republic", "SZ": "eswatini|swaziland", "TL": "timor leste|east timor",
    "TR": "turkey|turkiye", "TT": "trinidad and tobago", "TW": "taiwan|taiwan province of china|china taiwan province of china|taiwan china|chinese taipei",
    "TZ": "tanzania|united republic of tanzania|tanzania united republic of", "US": "united states|united states of america|usa|america",
    "VA": "vatican|vatican city|holy see", "VC": "saint vincent and the grenadines|saint vincent",
    "VE": "venezuela|venezuela rb|venezuela bolivarian republic of", "VG": "british virgin islands", "VI": "virgin islands us|us virgin islands|united states virgin islands",
    "VN": "vietnam|viet nam", "XK": "kosovo|kosovo under unscr 1244", "YE": "yemen|yemen republic",
}
WORDS = {"st": "saint", "rep": "republic", "dem": "democratic", "is": "islands"}


def simplify(name):
    """'Congo, Dem. Rep.' -> 'congo democratic republic': no accents, punctuation or abbreviations."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    s = re.sub(r"['`.]", "", re.sub(r"\[[^\]]*\]", "", s))  # drop footnote marks such as [a]
    words = [WORDS.get(w, w) for w in re.findall(r"[a-z0-9]+", s)]
    if words[:1] == ["the"]:
        words = words[1:]
    return " ".join(words)


@functools.lru_cache(maxsize=1)
def _names():
    c = countries()
    by_code = {m["code"]: i for i, m in enumerate(c.meta)}
    names = {}
    for code, i in by_code.items():
        names.setdefault(code.lower(), i)
    for code, text in ALIASES.items():
        if code in by_code:
            for name in text.split("|"):
                names[name] = by_code[code]
    for m in sorted(maps.names("countries_10m"), key=lambda m: -(m.get("pop_est") or 0)):
        i = by_code.get(m.get("iso2") or "")
        if i is not None:
            for f in ("id", "iso3", "name", "name_long", "admin"):
                if m.get(f) and str(m[f]) != "-99":
                    names.setdefault(simplify(m[f]), i)
    for i, m in enumerate(c.meta):
        names.setdefault(simplify(m["name"]), i)
    return names


@functools.lru_cache(maxsize=8192)
def country_index(name):
    """Country name, ISO2 or ISO3 code in any common spelling -> index in the 3D world, or None."""
    text = str(name).strip()
    code = _names().get(text.lower()) if len(text) == 2 else None  # IS and ST are Iceland and São Tomé, not "Islands", "Saint"
    return code if code is not None else _names().get(simplify(text)) if text else None


@functools.lru_cache(maxsize=1)
def continents():
    """'Africa' -> indices of its countries."""
    out = {}
    by_code = countries().index
    islands = {"MU": "africa", "SC": "africa", "SH": "africa", "MV": "asia", "IO": "asia"}  # "Seven seas" in the map data
    main = {}  # far-away territories share the code of their country: the part with the most people decides
    for m in maps.names("countries_10m"):
        if m.get("iso2") and (m["pop_est"] or 0) >= (main.get(m["iso2"], m)["pop_est"] or 0):
            main[m["iso2"]] = m
    for m in main.values():
        code = m.get("iso2") or ""
        if code in by_code and m.get("continent"):
            out.setdefault(islands.get(code, m["continent"].lower()), set()).add(by_code[code])
    return out


def country_set(refs):
    """Names, codes, 'continent:Africa', 'all' (the 193 UN members, Vatican City and Palestine) or
    'everything' (with territories) -> list of indices in the given order."""
    out = []
    c = countries()
    for ref in refs if isinstance(refs, (list, tuple)) else [refs]:
        text = str(ref).strip()
        if text.lower() == "all":
            hit = np.flatnonzero(c.un).tolist()
        elif text.lower() == "everything":
            hit = list(range(c.n))
        elif text.lower().startswith("continent:"):
            hit = sorted(continents().get(text.split(":", 1)[1].strip().lower(), ()))
        else:
            hit = [] if country_index(text) is None else [country_index(text)]
        if not hit:
            raise ValueError(f"unknown country '{ref}'")
        out += [i for i in hit if i not in out]
    return out


# ---------------------------------------------------------------- numbers
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9,
          "t": 1e12, "tn": 1e12, "trillion": 1e12}


def number(text, comma_decimal=False):
    """'1,234.5', '$1.2 billion', '12%' or '1.4M' -> float. Empty cells and marks such as '..' -> None."""
    s = str(text).strip().replace("\u00a0", " ").replace("\u2212", "-")
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", s)
    s = s.replace(".", "").replace(",", ".") if comma_decimal else s.replace(",", "")
    m = re.fullmatch(r"[^\d.\-]*(-?\s?\d[\d ]*\.?\d*(?:[eE][+-]?\d+)?|-?\.\d+)\s*([a-zA-Z]*)[^\w]*", s)
    if not m or m.group(2) and m.group(2).lower() not in _SCALE:
        return None
    return float(m.group(1).replace(" ", "")) * _SCALE.get(m.group(2).lower(), 1.0)


def _year(text):
    m = re.fullmatch(r"\s*(\d{4})(?:\.0)?(?:\s*\[YR\d{4}\])?\s*", str(text))
    return int(m.group(1)) if m and 1000 <= int(m.group(1)) <= 2500 else None


class Table:
    """One column of numbers per country, or a series of years per country."""

    def __init__(self, path, column=None, where=None):
        self.path = path
        rows, comma_decimal = self._read(path)
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        found = [sum(country_index(r[j]) is not None for r in rows) for j in range(width)]
        who = int(np.argmax(found))
        if found[who] < 1:
            raise ValueError(f"{path}: no column with country names or codes found")
        first = next(i for i, r in enumerate(rows) if country_index(r[who]) is not None)
        body = [r for r in rows[first:] if country_index(r[who]) is not None]
        share = lambda j: np.mean([number(r[j], comma_decimal) is not None for r in body if r[j].strip()] or [0])
        numeric = [j for j in range(width) if j != who and share(j) > 0.6]
        header, top = [f"column {j + 1}" for j in range(width)], 0
        for i in range(first):  # the header is the row above the numbers whose own cells are words or years
            cells = [rows[i][j] for j in numeric if rows[i][j].strip()]
            if cells and all(number(x, comma_decimal) is None or _year(x) for x in cells):
                header, top = [x.strip() for x in rows[i]], i + 1
                break
        self.header = header
        body = rows[top:]
        for key, value in (where or {}).items():
            j = self._find(key)
            body = [r for r in body if r[j].strip().lower() == str(value).strip().lower()]
            if not body:
                raise ValueError(f"{path}: no row where {key} is {value!r}")
        year_columns = [j for j in numeric if _year(header[j])]
        year_of_row = next((j for j in numeric if header[j].lower() in ("year", "date", "time", "jahr", "annee")), None)
        skip = {"rank", "#", "no", "no.", "position", "year", "date", "time", "time code", "country code", "numeric code"}
        values = [j for j in numeric if j not in year_columns and header[j].lower() not in skip]
        self.columns = [header[j] for j in values]
        pick = None
        if column is not None:
            pick = self._find(column)
        elif not (len(year_columns) >= 2) or not values:
            pick = values[0] if values else None
        self.column = header[pick] if pick is not None else None
        if pick is not None and pick in year_columns:
            year_columns = []
        if pick is None and not year_columns:
            raise ValueError(f"{path}: no column with numbers found. Columns: {', '.join(header)}")
        # (country, year) -> value; tables without years use one column of data
        years = sorted({_year(header[j]) for j in year_columns}) if pick is None else \
            sorted({_year(r[year_of_row]) for r in body} - {None}) if year_of_row is not None else []
        self.years = np.array(years, float)
        slot = {y: k for k, y in enumerate(years)}
        n = countries().n
        self.data = np.full((max(1, len(years)), n), np.nan)
        world = np.full(max(1, len(years)), np.nan)
        self.used, self.skipped = set(), []
        for r in body:
            name = r[who].strip()
            i = country_index(name)
            if i is None and simplify(name) != "world":
                if name and name not in self.skipped:
                    self.skipped.append(name)
                continue
            target = world if i is None else self.data[:, i]
            cells = [(slot[_year(header[j])], r[j]) for j in year_columns] if pick is None else \
                [(slot.get(_year(r[year_of_row])), r[pick])] if years else [(0, r[pick])]
            for k, cell in cells:
                v = number(cell, comma_decimal)
                if v is not None and k is not None:
                    target[k] = v
                    if i is not None:
                        self.used.add(i)
        if not self.used:
            raise ValueError(f"{path}: column '{self.column}' has no numbers next to the country names")
        self.world = world if np.isfinite(world).any() else None
        for series in [self.data[:, i] for i in self.used] + ([world] if self.world is not None else []):
            ok = np.isfinite(series)  # fill gaps between two known years, never before the first or after the last
            if len(years) > 1 and ok.sum() > 1:
                a, b = np.flatnonzero(ok)[[0, -1]]
                series[a:b + 1] = np.interp(self.years[a:b + 1], self.years[ok], series[ok])

    @staticmethod
    def _read(path):
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        lines = [x for x in text.splitlines() if x.strip()]
        sep = max(",;\t|", key=lambda d: sum(min(x.count(d), 3) for x in lines[:40]))
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=sep) if any(x.strip() for x in r)]
        if not rows:
            raise ValueError(f"{path}: the file is empty")
        # a table separated by semicolons often writes 1.234,5
        comma = sep == ";" and len(re.findall(r"\d,\d", text)) > len(re.findall(r"\d\.\d", text))
        return rows, comma

    def _find(self, name):
        for j, h in enumerate(self.header):
            if h.lower() == str(name).strip().lower():
                return j
        hits = [j for j, h in enumerate(self.header) if str(name).strip().lower() in h.lower()]
        if len(hits) == 1:
            return hits[0]
        raise ValueError(f"{self.path}: no column '{name}'. Columns: {', '.join(h for h in self.header if h)}")

    def _row(self, year):
        if len(self.years) < 2 or year is None:
            return len(self.data) - 1, len(self.data) - 1, 0.0
        x = float(np.interp(year, self.years, np.arange(len(self.years))))
        i = min(int(x), len(self.years) - 2)
        return i, i + 1, x - i

    def at(self, year=None):
        """Values of every country at a (fractional) year; nan where the table has none."""
        i, j, f = self._row(year)
        return self.data[i] if f == 0 else self.data[j] if f == 1 else self.data[i] + (self.data[j] - self.data[i]) * f

    def total(self, year=None, only=None):
        """The table's own World row, or the sum of its countries. The sum of some countries when only these are shown."""
        if self.world is None or only is not None and not np.all(only):
            return float(np.nansum(self.at(year) if only is None else self.at(year)[np.asarray(only) > 0]))
        i, j, f = self._row(year)
        return float(self.world[i] + (self.world[j] - self.world[i]) * f if f else self.world[i])

    def report(self):
        span = f", {self.years[0]:.0f}-{self.years[-1]:.0f}" if len(self.years) > 1 else ""
        out = [f"{self.path}: {len(self.used)} countries" + (f", column '{self.column}'" if self.column else "") + span]
        if len(self.columns) > 1:
            out.append(f"  other columns: {', '.join(c for c in self.columns if c != self.column)}")
        gone = [countries().meta[i]["name"] for i in np.flatnonzero(countries().un) if i not in self.used]
        if gone:
            out.append(f"  without data: {', '.join(gone[:12])}" + (f" and {len(gone) - 12} more" if len(gone) > 12 else ""))
        if self.skipped:
            out.append(f"  rows that are not a country: {', '.join(self.skipped[:12])}"
                       + (f" and {len(self.skipped) - 12} more" if len(self.skipped) > 12 else ""))
        return out


def write_number(v, style="short", decimals=None):
    """1476625576 -> '1.48B' (short), '1.48 billion' (words) or '1,476,625,576' (plain)."""
    if v is None or not np.isfinite(v):
        return "no data"
    unit = ""
    if style != "plain":
        for size, short, word in ((1e12, "T", " trillion"), (1e9, "B", " billion"), (1e6, "M", " million"), (1e3, "K", "")):
            if abs(v) >= size * 0.9995 and (size > 1e3 or style == "short" and abs(v) >= 1e4):
                v, unit = v / size, short if style == "short" else word
                break
    if decimals is None:
        decimals = 0 if abs(v) >= 100 or abs(v - round(v)) < 1e-9 else 1 if abs(v) >= 10 else 2
        text = f"{v:,.{decimals}f}"
        return (text.rstrip("0").rstrip(".") if "." in text else text) + unit
    return f"{v:,.{int(decimals)}f}{unit}"
