import unittest
from unittest.mock import patch

from moonjoy import wallpaper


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
