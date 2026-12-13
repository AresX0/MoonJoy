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
