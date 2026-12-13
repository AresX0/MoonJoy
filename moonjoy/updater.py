"""Check GitHub for updates without downloading or running installers."""

import json
import re
from urllib.request import Request, urlopen


RELEASES_PAGE_URL = "https://github.com/AresX0/MoonJoy/releases/latest"
RELEASES_LATEST_URL = "https://api.github.com/repos/AresX0/MoonJoy/releases/latest"
MAX_RELEASE_BYTES = 1024 * 1024


class UpdateError(RuntimeError):
    """Raised when checking for updates fails."""


def _version_tuple(value: str) -> tuple[int, ...]:
    """Parse semantic-ish version strings into a tuple for comparison."""
    cleaned = value.strip().lstrip("v")
    numbers = [int(x) for x in re.findall(r"\d+", cleaned)]
    return tuple(numbers) if numbers else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True when *latest* is newer than *current*."""
    return _version_tuple(latest) > _version_tuple(current)


def get_latest_version() -> str:
    """Fetch and validate the latest release tag from GitHub."""
    req = Request(
        RELEASES_LATEST_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "MoonJoy-Updater",
        },
    )
    try:
        with urlopen(req, timeout=20) as response:
            body = response.read(MAX_RELEASE_BYTES + 1)
        if len(body) > MAX_RELEASE_BYTES:
            raise UpdateError("GitHub release metadata exceeded the size limit.")
        data = json.loads(body)
    except (OSError, ValueError, RecursionError) as exc:
        raise UpdateError(f"Unable to fetch latest release: {exc}") from exc

    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}", tag):
        raise UpdateError("GitHub did not return a valid MoonJoy release tag.")
    return tag.removeprefix("v")
