"""Location of versioned JSON defaults in a wheel or a source checkout."""

from pathlib import Path


_PACKAGE = Path(__file__).resolve().parent
CONFIG_DIR = _PACKAGE / "config"
if not CONFIG_DIR.is_dir() and _PACKAGE.parent.name == "src":
    CONFIG_DIR = _PACKAGE.parent.parent / "config"
