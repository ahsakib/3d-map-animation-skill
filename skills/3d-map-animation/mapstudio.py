#!/usr/bin/env python3
"""Curio Map Studio Lite launcher. Run from any folder:

    python /path/to/curio-map-studio-lite/mapstudio.py check  my-video.json
    python /path/to/curio-map-studio-lite/mapstudio.py sheet  my-video.json
    python /path/to/curio-map-studio-lite/mapstudio.py render my-video.json
"""
import os
import sys

# One maths thread per process; frames are rendered in parallel processes instead.
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _stream in (sys.stdout, sys.stderr):  # Windows would send "Türkiye" to an agent in an old code page
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    from cms.cli import main as run
    try:
        run()
    except ImportError as e:  # a new computer: say what to install
        if (e.name or "").startswith("cms"):
            raise
        if ".so" in str(e):  # Linux without a desktop, such as a server or a cloud machine
            sys.exit(f"{e}\nThis computer has no graphics libraries. On Ubuntu or Debian install them once (without sudo if you are root):\n"
                     "  sudo apt-get update && sudo apt-get install -y libegl1 libgl1 libgl1-mesa-dri")
        sys.exit(f"Missing Python package ({e.name}). Install the requirements first:\n"
                 f"  python -m pip install -r \"{os.path.join(os.path.dirname(os.path.abspath(__file__)), 'requirements.txt')}\"")


if __name__ == "__main__":
    main()
