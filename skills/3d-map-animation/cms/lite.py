"""What the free version leaves out, and the few helpers it needs itself."""
import shutil

FULL = "https://shakibster40.gumroad.com/l/curio-map-studio?utm_source=lite&utm_medium=app"
ABOUT = f"720p, free version. In the full version the same file renders in Full HD, and you can add a voice and subtitles: {FULL}"
PAID = ("subtitles", "ranking", "remove", "paint", "focus", "legend", "arc", "pin", "label", "callout", "stat", "clocks", "photo", "highlight",
        "circle", "true_size", "line", "route", "measure", "scalebar", "end_card", "terminal", "progress", "brand")


def full(what):
    return f"{what} needs the full version of Curio Map Studio: {FULL}"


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


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise RuntimeError("ffmpeg not found: install it or run  pip install imageio-ffmpeg")
