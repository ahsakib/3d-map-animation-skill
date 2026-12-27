"""What the free version leaves out, and the few helpers it needs itself."""
import os
import shutil
import tempfile
from pathlib import Path

HOME = "https://github.com/ahsakib/3d-map-animation-skill"
PAID = ("subtitles", "ranking", "remove", "paint", "focus", "legend", "arc", "pin", "label", "callout", "stat", "clocks", "photo", "highlight",
        "circle", "true_size", "line", "route", "measure", "scalebar", "end_card", "terminal", "progress", "brand", "bars")


def full(what):
    return f"{what} is not part of this free version. What it can do: {HOME}"


SAY = full("\"say\" (free AI voice with subtitles)") + "\nIn this free version, delete \"say\" and give every scene a \"duration\" in seconds."


def limit(spec, scale):
    """The free version renders up to 720p. Positions in a spec stay the same as in the full version."""
    return min(float(scale), 720 / min(spec.W, spec.H))


class VoiceError(RuntimeError):
    pass


class Narration:
    """Scenes of the free version have no spoken line."""
    settings = {"lead": 0.0, "gap": 0.0}

    def __init__(self, data, folder=None, base_dir="."):
        pass

    def line(self, scene):
        return None


def folder_of(spec_path):
    return None


def cache_dir():
    """The patches of a "fit" video are worked out once and wait here for the other processes."""
    d = Path(os.environ.get("CMS_CACHE") or Path(tempfile.gettempdir()) / "curio-map-studio")
    d.mkdir(parents=True, exist_ok=True)
    return d


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise RuntimeError("ffmpeg not found: install it or run  pip install imageio-ffmpeg")
