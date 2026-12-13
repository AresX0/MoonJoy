"""Check GitHub releases and install digest-verified Windows updates."""

import ctypes
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from http.client import HTTPException
from urllib.request import Request, urlopen


RELEASES_PAGE_URL = "https://github.com/AresX0/MoonJoy/releases/latest"
RELEASES_LATEST_URL = "https://api.github.com/repos/AresX0/MoonJoy/releases/latest"
MAX_RELEASE_BYTES = 1024 * 1024
MAX_INSTALLER_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class WindowsInstaller:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    installer: WindowsInstaller | None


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


def get_latest_release() -> Release:
    """Validate release metadata and the exact Windows asset URL and digest."""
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
    except (OSError, HTTPException, ValueError, RecursionError) as exc:
        raise UpdateError(f"Unable to fetch latest release: {exc}") from exc

    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}", tag):
        raise UpdateError("GitHub did not return a valid MoonJoy release tag.")
    version = tag.removeprefix("v")
    assets = data.get("assets", [])
    if not isinstance(assets, list):
        raise UpdateError("GitHub returned invalid installer metadata.")
    expected_name = f"MoonJoy-{version}-win64.msi"
    installer = None
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != expected_name:
            continue
        url = asset.get("browser_download_url")
        digest = asset.get("digest")
        size = asset.get("size")
        if (
            not isinstance(url, str)
            or url != f"https://github.com/AresX0/MoonJoy/releases/download/{tag}/{expected_name}"
            or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            or type(size) is not int or not 0 < size <= MAX_INSTALLER_BYTES
        ):
            raise UpdateError("The Windows installer has no valid GitHub SHA-256 digest, size, or URL.")
        installer = WindowsInstaller(url, size, digest.removeprefix("sha256:"))
        break
    return Release(version, installer)


def get_latest_version() -> str:
    return get_latest_release().version


def download_windows_installer(installer: WindowsInstaller) -> str:
    """Stream into fresh private staging; reject truncated or altered bytes."""
    directory = tempfile.mkdtemp(prefix="moonjoy-update-")
    path = os.path.join(directory, "MoonJoy.msi")
    try:
        request = Request(installer.url, headers={"User-Agent": "MoonJoy-Updater"})
        digest = hashlib.sha256()
        size = 0
        with urlopen(request, timeout=60) as response, open(path, "xb") as handle:
            if not response.geturl().startswith("https://"):
                raise UpdateError("The installer download redirected to an insecure connection.")
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > installer.size:
                    raise UpdateError("Installer download exceeded its expected size.")
                digest.update(chunk)
                handle.write(chunk)
        if size != installer.size or not hmac.compare_digest(digest.hexdigest(), installer.sha256):
            raise UpdateError("Installer verification failed. The download will not be installed.")
        return path
    except (OSError, HTTPException, UpdateError) as exc:
        try:
            shutil.rmtree(directory)
        except OSError as cleanup_error:
            raise UpdateError(f"Update download failed: {exc}. Could not remove {directory}: {cleanup_error}") from cleanup_error
        raise UpdateError(f"Unable to download the update: {exc}") from exc


def _windows_installer_executable() -> str:
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise UpdateError("Could not locate the Windows system installer.")
    return os.path.join(buffer.value, "msiexec.exe")


def install_windows_update(path: str, installer: WindowsInstaller) -> None:
    """Recheck the file, then open the trusted MSI UI without an elevated script."""
    if sys.platform != "win32":
        raise UpdateError("Automatic installation is currently supported on Windows only.")
    try:
        with open(path, "rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
            size = handle.tell()
        if size != installer.size or not hmac.compare_digest(digest, installer.sha256):
            raise UpdateError("The staged installer changed. Installation was cancelled.")
        subprocess.Popen(
            [_windows_installer_executable(), "/i", path, "/norestart"],
            close_fds=True,
        )
    except OSError as exc:
        raise UpdateError(f"Could not start Windows Installer: {exc}") from exc
