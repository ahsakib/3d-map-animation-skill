# Curio Map Studio Lite: instructions for coding agents

This folder makes 3D map videos from a CSV file with countries and numbers, and "How many countries fit inside X?" Shorts. When the user asks for a 3D map video, a population or data map, a geography Short from a table, or how many countries fit inside another one, follow `SKILL.md`. `docs/SPEC.md` is the JSON reference and `examples/` holds three finished files to start from.

```bash
python mapstudio.py check  video.json
python mapstudio.py sheet  video.json      # look at the JPG before rendering
python mapstudio.py render video.json
python mapstudio.py find   "place name"
python mapstudio.py fit    "Japan"         # facts for "How many countries fit inside Japan?"
python mapstudio.py doctor                 # does 3D work on this computer?
```

If an import fails, run `python -m pip install -r requirements.txt` first (`python3` where `python` is missing; if pip refuses with "externally-managed-environment", make a virtual environment with `python3 -m venv .venv` and use `.venv/bin/python`). Do not edit `cms/`. Write new JSON, CSV and MP4 files in the user's project folder.
