"""Background wallpaper rotator daemon."""

import os
import signal
import sys
import time

from moonjoy import __version__
from moonjoy.config import _config_path, load_config, seconds_setting
from moonjoy.image_scanner import scan_images
from moonjoy.nasa_schedule import WallpaperSchedule
from moonjoy.wallpaper import set_wallpaper


def _lock_path() -> str:
    return os.path.join(os.path.dirname(_config_path()), "wallpaper_daemon.pid")


def _pid_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # On Windows, os.kill(pid, 0) calls TerminateProcess and would
        # actually terminate the target. Use OpenProcess with a query-only
        # access right to safely test whether the pid is alive.
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid)
            )
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    STILL_ACTIVE = 259
                    return exit_code.value == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except OSError:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock(lock_path: str) -> tuple[int, str | None]:
    """Return the rotator's PID and version; rotators before 1.1.7 recorded only the PID."""
    try:
        with open(lock_path, "r", encoding="utf-8") as handle:
            fields = handle.read(100).split()
        return int(fields[0]), fields[1] if len(fields) > 1 else None
    except (OSError, ValueError, IndexError):
        return 0, None


def _windows_process_image(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, wintypes.DWORD(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)


def _windows_process_name(pid: int) -> str | None:
    """Return the executable name Windows recorded when the process started."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return None
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == pid:
                return entry.szExeFile
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return None
    finally:
        kernel32.CloseHandle(snapshot)


def _is_installed_moonjoy(pid: int, image: str | None) -> bool:
    if image is None:
        return False
    executable = sys.executable
    if os.path.normcase(os.path.abspath(image)) == os.path.normcase(os.path.abspath(executable)):
        return True
    # Windows Installer moves a running executable it replaces into a rollback
    # file such as C:\Config.Msi\5c0d2b0.rbf, so match it by its original name.
    folder, name = os.path.split(image)
    return (
        name.lower().endswith(".rbf")
        and os.path.basename(folder).lower() == "config.msi"
        and (_windows_process_name(pid) or "").lower() == os.path.basename(executable).lower()
    )


def _terminate_windows_process(pid: int, timeout_ms: int = 10000) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x0001 | 0x00100000, False, wintypes.DWORD(pid))  # TERMINATE | SYNCHRONIZE
    if not handle:
        return False
    try:
        if not kernel32.TerminateProcess(handle, 0):
            return False
        return kernel32.WaitForSingleObject(handle, timeout_ms) == 0
    finally:
        kernel32.CloseHandle(handle)


def stop_outdated_rotator() -> bool:
    """Stop a running wallpaper rotator left over from an older installed version.

    Only the installed Windows app does this, and only when the running process
    is the same MoonJoy executable, so an unrelated process that reused the PID
    is never touched. Returns True when an outdated rotator was stopped.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    pid, version = _read_lock(_lock_path())
    if not pid or version == __version__ or pid == os.getpid() or not _pid_exists(pid):
        return False
    if not _is_installed_moonjoy(pid, _windows_process_image(pid)):
        return False
    return _terminate_windows_process(pid)


def _acquire_lock() -> tuple[int, str] | tuple[None, str]:
    """Acquire a simple single-instance lock file for the wallpaper daemon."""
    lock_path = _lock_path()
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {__version__}".encode("utf-8"))
            return fd, lock_path
        except FileExistsError:
            existing_pid, _ = _read_lock(lock_path)

            if existing_pid and _pid_exists(existing_pid):
                return None, lock_path

            try:
                os.remove(lock_path)
            except OSError:
                return None, lock_path


def run_wallpaper_daemon(quiet: bool = False) -> int:
    """Rotate desktop wallpaper at the configured interval."""
    lock_fd, lock_path = _acquire_lock()
    if lock_fd is None:
        if not quiet:
            print("MoonJoy wallpaper rotator is already running.")
        # Use a successful exit code so launchd/systemd treat this as a
        # clean no-op rather than a crash-and-retry trigger. macOS launchd
        # is configured with KeepAlive.SuccessfulExit=False and Linux
        # systemd uses Restart=on-failure, so exit 0 stops the loop.
        return 0

    config = load_config()
    from moonjoy.image_scanner import get_images_dir
    images_dir = get_images_dir(config.get("images_dir", ""))
    images = scan_images(images_dir=images_dir, shuffle=config.get("shuffle", True))

    def log(message: str = ""):
        if not quiet:
            print(message)

    if not images:
        log(f"No images found in: {images_dir}")
        os.close(lock_fd)
        try:
            os.remove(lock_path)
        except OSError:
            pass
        return 1

    interval = seconds_setting(config, "wallpaper_interval")
    fit_mode = config.get("fit_mode", "fit")
    wallpaper_overlay = config.get("wallpaper_overlay", True)
    schedule = WallpaperSchedule() if wallpaper_overlay else None
    overlay_opacity = config.get("overlay_opacity", 0.85)
    set_lockscreen = sys.platform == "linux" and config.get("apply_to_lockscreen", True)

    log("MoonJoy Wallpaper Rotator")
    log(f"  Found {len(images)} images")
    log(f"  Changing every {interval} seconds")
    log(f"  Fit mode: {fit_mode}")
    log(f"  Overlay: {'on' if wallpaper_overlay else 'off'}")
    log(f"  Lock screen: {'on' if set_lockscreen else 'off'}")
    if sys.platform == "win32" and config.get("apply_to_lockscreen", True):
        log("  Use Windows Settings to change the lock screen.")
    log("  Press Ctrl+C to stop\n")

    # Graceful shutdown
    running = True

    def _stop(signum, frame):
        nonlocal running
        running = False
        log("\nStopping wallpaper rotator...")

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    idx = 0
    overlay_page = 0
    shuffle = config.get("shuffle", True)
    installed = _installed_stamp()
    restart = False
    config_stamp = _config_stamp()
    page_seconds = seconds_setting(config, "overlay_scroll_speed")
    next_image = time.monotonic()
    next_page = next_image + page_seconds
    path = None
    while running:
        if installed is not None and _installed_stamp() not in (installed, None):
            # Let the installer finish writing the new executable first.
            changed = _installed_stamp()
            time.sleep(15)
            if changed is None or _installed_stamp() != changed:
                continue
            log("  MoonJoy was updated — restarting the wallpaper rotator.")
            restart = True
            break

        if _config_stamp() != config_stamp:
            # Apply timing changes saved from the settings window without a restart.
            config_stamp = _config_stamp()
            config = load_config()
            now = time.monotonic()
            interval = seconds_setting(config, "wallpaper_interval")
            page_seconds = seconds_setting(config, "overlay_scroll_speed")
            fit_mode = config.get("fit_mode", fit_mode)
            overlay_opacity = config.get("overlay_opacity", overlay_opacity)
            next_image = min(next_image, now + interval)
            next_page = min(next_page, now + page_seconds)

        now = time.monotonic()
        new_image = path is None or now >= next_image
        new_page = schedule is not None and path is not None and now >= next_page
        if not (new_image or new_page):
            time.sleep(max(0.05, min(1.0, next_image - now, next_page - now)))
            continue

        if new_page:
            overlay_page += 1
            next_page = now + page_seconds
        if new_image:
            # Once we've shown every image, rescan & reshuffle for a fresh cycle
            if idx >= len(images):
                images = scan_images(images_dir=images_dir, shuffle=shuffle)
                if not images:
                    log("  No images found, stopping.")
                    break
                idx = 0
                log(f"  Completed full cycle — reshuffled {len(images)} images")
            path = images[idx]
            idx += 1
            next_image = now + interval

        overlay_lines = schedule.overlay_lines() if schedule is not None else None
        success = set_wallpaper(path, fit_mode,
                                overlay_lines=overlay_lines,
                                overlay_opacity=overlay_opacity,
                                set_lockscreen=set_lockscreen,
                                overlay_page=overlay_page)
        if new_image:
            log(f"  [{idx}/{len(images)}] {'Wallpaper' if success else 'Failed'}: {path}")

    log("Wallpaper rotator stopped.")
    os.close(lock_fd)
    try:
        os.remove(lock_path)
    except OSError:
        pass
    if restart:
        from moonjoy.autostart import spawn_wallpaper_background
        try:
            spawn_wallpaper_background()
        except OSError as exc:
            log(f"  Could not restart the wallpaper rotator: {exc}")
            return 1
    return 0


def _config_stamp() -> tuple[int, int] | None:
    try:
        info = os.stat(_config_path())
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _installed_stamp() -> tuple[int, int] | None:
    """Identify the installed executable so a running rotator notices updates."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    try:
        info = os.stat(sys.executable)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


if __name__ == "__main__":
    sys.exit(run_wallpaper_daemon())
