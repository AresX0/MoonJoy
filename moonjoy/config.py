"""Configuration management for MoonJoy."""

import json
import math
import os
import sys

CONFIG_FILENAME = "moonjoy_config.json"

DEFAULTS = {
    "slideshow_interval": 10,       # seconds between slides in screensaver
    "wallpaper_interval": 300,      # seconds between wallpaper changes (5 min)
    "transition": "fade",           # fade or cut
    "shuffle": True,
    "fit_mode": "fit",              # fit, fill, stretch, center
    "show_overlay": True,           # show NASA mission info overlay on screensaver
    "wallpaper_overlay": True,      # burn NASA overlay onto desktop wallpaper
    "apply_to_lockscreen": True,    # also set as the GNOME lock screen on Linux
    "overlay_opacity": 0.85,        # overlay background opacity
    "overlay_scroll_speed": 30,     # seconds between overlay scroll steps / wallpaper overlay pages
    "wallpaper_autostart": False,   # run wallpaper rotator at user login
    "minimize_on_wallpaper_start": True,
    "images_dir": "",               # custom images directory (empty = auto-detect)
    "hidden_launch_companies": [],  # launch companies hidden from the wallpaper schedule
}


def _config_path() -> str:
    """Platform-appropriate config file location."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.join(os.path.expanduser("~"), ".config"))
    config_dir = os.path.join(base, "MoonJoy")
    os.makedirs(config_dir, exist_ok=True)
    return os.path.join(config_dir, CONFIG_FILENAME)


def load_config(path: str | None = None) -> dict:
    """Load config from disk, falling back to defaults."""
    cfg = dict(DEFAULTS)
    path = _config_path() if path is None else path
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            try:
                saved = json.load(f)
                if isinstance(saved, dict):
                    cfg.update(saved)
            except (json.JSONDecodeError, ValueError):
                pass
    return cfg


def save_config(cfg: dict) -> None:
    """Persist config to disk."""
    path = _config_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def seconds_setting(cfg: dict, key: str) -> float:
    """Return a positive number of seconds, falling back to the default for bad values."""
    try:
        value = float(cfg.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        value = float("nan")
    if not math.isfinite(value) or value <= 0:
        return float(DEFAULTS[key])
    return max(1.0, value)
