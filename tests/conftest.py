"""
pytest configuration: add project root to sys.path and provide a
lightweight mock for the `simplekml` package so that geometry tests
can run without the optional KML dependency being installed.
"""
import sys
import types
from pathlib import Path

# Allow imports from the project root
sys.path.insert(0, str(Path(__file__).parent.parent))


def _make_simplekml_mock():
    """Return a minimal mock of the simplekml module."""
    mod = types.ModuleType("simplekml")

    class Color:
        white = "ffffffff"
        yellow = "ff00ffff"
        orange = "ff0080ff"
        green = "ff00ff00"
        cyan = "ffffff00"
        blue = "ffff0000"
        magenta = "ffff00ff"
        red = "ff0000ff"
        yellowgreen = "ff32cd9a"

        @staticmethod
        def changealphaint(alpha, color):
            return color

    class _Folder:
        def newpolygon(self, name=""):
            p = types.SimpleNamespace()
            p.outerboundaryis = []
            p.style = types.SimpleNamespace(
                linestyle=types.SimpleNamespace(color="", width=1),
                polystyle=types.SimpleNamespace(color=""),
            )
            p.description = ""
            return p

    class Kml:
        def __init__(self, name=""):
            self.name = name

        def newfolder(self, name=""):
            return _Folder()

        def save(self, path):
            pass

    mod.Color = Color
    mod.Kml = Kml
    return mod


# Install the mock only if simplekml is not already available
if "simplekml" not in sys.modules:
    try:
        import simplekml  # noqa: F401
    except ImportError:
        sys.modules["simplekml"] = _make_simplekml_mock()
