import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from moonjoy import wallpaper


class OverlayLayoutTests(unittest.TestCase):
    def test_long_launch_name_wraps_with_its_date_on_the_next_page(self):
        image = Image.new("RGB", (1080, 1920))
        date_line = "▸ December 2027"
        launch_name = "Falcon 9 Block 5 | " + "Long rideshare payload name " * 8
        launch_name = launch_name.rstrip()
        lines = ["Earlier overlay line"] * 47 + [date_line, f"  {launch_name}"]
        visible = []
        original_text = ImageDraw.ImageDraw.text

        def record_text(draw, xy, text, **kwargs):
            box = draw.textbbox(xy, text, font=kwargs["font"])
            self.assertGreaterEqual(box[0], 0)
            self.assertLessEqual(box[2], image.width)
            visible.append(text)
            return original_text(draw, xy, text, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record_text):
            wallpaper.burn_overlay(image, lines, page=0)
            self.assertNotIn(date_line, visible)
            visible.clear()
            wallpaper.burn_overlay(image, lines, page=1)

        self.assertEqual(visible[0], date_line)
        self.assertGreater(len(visible), 2)
        self.assertEqual(" ".join(part.strip() for part in visible[1:]), launch_name)

    def test_artemis_section_stays_on_top_of_every_page(self):
        image = Image.new("RGB", (1920, 1080))
        artemis = ["═══ ARTEMIS PROGRAM ═══", "", "✓ Artemis I  [Completed]", ""]
        launches = ["═══ UPCOMING LAUNCHES ═══"] + [f"▸ Launch {n}" for n in range(200)]
        visible = []
        with patch.object(ImageDraw.ImageDraw, "text", lambda draw, xy, text, **kw: visible.append(text)):
            pages = []
            for page in range(3):
                visible.clear()
                wallpaper.burn_overlay(image, artemis + launches, page=page)
                pages.append(list(visible))

        for lines in pages:
            self.assertEqual(lines[:len(artemis)], artemis)
        self.assertEqual(pages[0][len(artemis)], launches[0])
        self.assertNotEqual(pages[1][len(artemis)], pages[0][len(artemis)])
        self.assertNotIn("▸ Launch 199", pages[0] + pages[1])


class LockScreenTests(unittest.TestCase):
    def test_windows_desktop_update_does_not_dispatch_lock_screen_sync(self):
        # Older configs can still request lock-screen sync.
        with (
            patch.object(wallpaper.platform, "system", return_value="Windows"),
            patch.object(wallpaper, "_prepare_image", return_value="wallpaper.jpg"),
            patch.object(wallpaper, "_set_wallpaper_windows", return_value=True) as set_desktop,
            patch.object(wallpaper, "_set_lockscreen_windows", create=True) as set_lock_screen,
        ):
            self.assertTrue(wallpaper.set_wallpaper("image.jpg", set_lockscreen=True))

        set_desktop.assert_called_once_with("wallpaper.jpg")
        set_lock_screen.assert_not_called()

    def test_linux_lock_screen_sync_still_works(self):
        with (
            patch.object(wallpaper.platform, "system", return_value="Linux"),
            patch.object(wallpaper, "_prepare_image", return_value="wallpaper.jpg"),
            patch.object(wallpaper, "_set_wallpaper_linux", return_value=True),
            patch.object(wallpaper, "_set_lockscreen_linux") as set_lock_screen,
        ):
            self.assertTrue(wallpaper.set_wallpaper("image.jpg", set_lockscreen=True))

        set_lock_screen.assert_called_once_with("wallpaper.jpg")

class OutdatedRotatorTests(unittest.TestCase):
    def _stop(self, lock_text, image):
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from moonjoy import wallpaper_daemon

        exe = r"C:\Program Files (x86)\Platysoft\MoonJoy\MoonJoy.exe"
        with TemporaryDirectory() as directory:
            lock = Path(directory) / "wallpaper_daemon.pid"
            lock.write_text(lock_text)
            with (
                patch.object(wallpaper_daemon.sys, "platform", "win32"),
                patch.object(wallpaper_daemon.sys, "frozen", True, create=True),
                patch.object(wallpaper_daemon.sys, "executable", exe),
                patch.object(wallpaper_daemon, "_lock_path", return_value=str(lock)),
                patch.object(wallpaper_daemon, "_pid_exists", return_value=True),
                patch.object(wallpaper_daemon, "_windows_process_image", return_value=image),
                patch.object(wallpaper_daemon, "_terminate_windows_process", return_value=True) as terminate,
            ):
                return wallpaper_daemon.stop_outdated_rotator(), terminate.call_args_list, exe

    def test_rotator_from_an_older_version_is_stopped(self):
        from moonjoy import __version__

        stopped, calls, exe = self._stop("22352", r"C:\Program Files (x86)\Platysoft\MoonJoy\MoonJoy.exe")
        self.assertTrue(stopped)
        self.assertEqual([call.args for call in calls], [(22352,)])
        self.assertEqual(self._stop(f"22352 {__version__}", exe)[:2], (False, []))

    def test_unrelated_process_that_reused_the_pid_is_never_stopped(self):
        self.assertEqual(self._stop("22352 1.1.5", r"C:\Windows\notepad.exe")[:2], (False, []))

    def test_rotator_whose_executable_the_installer_moved_is_stopped(self):
        from moonjoy import wallpaper_daemon

        rollback = r"C:\Config.Msi\5c0d2b0.rbf"
        with patch.object(wallpaper_daemon, "_windows_process_name", return_value="MoonJoy.exe"):
            self.assertTrue(self._stop("22352", rollback)[0])
        with patch.object(wallpaper_daemon, "_windows_process_name", return_value="setup.exe"):
            self.assertEqual(self._stop("22352", rollback)[:2], (False, []))


class RotatorTimingTests(unittest.TestCase):
    def test_overlay_pages_flip_at_scroll_speed_between_picture_changes(self):
        import os
        from tempfile import TemporaryDirectory
        from moonjoy import wallpaper_daemon

        clock = [0.0]
        shown = []

        class Done(Exception):
            pass

        def advance(seconds):
            clock[0] += seconds

        def record(path, fit_mode, overlay_page=0, **kwargs):
            shown.append((round(clock[0]), path, overlay_page))
            if len(shown) == 8:
                raise Done
            return True

        config = {"wallpaper_interval": 30, "overlay_scroll_speed": 5, "shuffle": False}
        with TemporaryDirectory() as directory:
            lock = os.path.join(directory, "wallpaper_daemon.pid")
            fd = os.open(lock, os.O_CREAT | os.O_WRONLY)
            try:
                with (
                    patch.object(wallpaper_daemon, "_acquire_lock", return_value=(fd, lock)),
                    patch.object(wallpaper_daemon, "load_config", return_value=config),
                    patch("moonjoy.image_scanner.get_images_dir", return_value=directory),
                    patch.object(wallpaper_daemon, "scan_images", return_value=["a.jpg", "b.jpg"]),
                    patch.object(wallpaper_daemon, "WallpaperSchedule") as schedule,
                    patch.object(wallpaper_daemon, "_installed_stamp", return_value=None),
                    patch.object(wallpaper_daemon, "_config_stamp", return_value=None),
                    patch.object(wallpaper_daemon.signal, "signal"),
                    patch.object(wallpaper_daemon.time, "monotonic", lambda: clock[0]),
                    patch.object(wallpaper_daemon.time, "sleep", advance),
                    patch.object(wallpaper_daemon, "set_wallpaper", side_effect=record),
                ):
                    schedule.return_value.overlay_lines.return_value = ["line"]
                    with self.assertRaises(Done):
                        wallpaper_daemon.run_wallpaper_daemon(quiet=True)
            finally:
                os.close(fd)

        self.assertEqual(shown, [
            (0, "a.jpg", 0), (5, "a.jpg", 1), (10, "a.jpg", 2), (15, "a.jpg", 3),
            (20, "a.jpg", 4), (25, "a.jpg", 5), (30, "b.jpg", 6), (35, "b.jpg", 7),
        ])
