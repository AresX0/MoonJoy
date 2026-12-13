import hashlib
import io
import json
import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from moonjoy import gui, updater


class UpdateTests(unittest.TestCase):
    def test_reads_version_and_only_opens_official_release_page(self):
        release = {"tag_name": "v99.1.0", "html_url": "https://example.com/other-release"}
        app = Mock()
        app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        with (
            patch.object(gui.sys, "platform", "linux"),
            patch.object(updater, "urlopen", return_value=io.BytesIO(json.dumps(release).encode())),
            patch.object(gui.messagebox, "askyesno", return_value=True) as confirm,
            patch.object(gui.webbrowser, "open", return_value=True) as open_page,
        ):
            gui.SettingsApp._do_update_check(app)

        self.assertIn("MoonJoy 99.1.0 is available", confirm.call_args.args[1])
        open_page.assert_called_once_with("https://github.com/AresX0/MoonJoy/releases/latest")

    def test_reports_invalid_release_metadata_in_gui(self):
        app = Mock()
        with patch.object(updater, "urlopen", return_value=io.BytesIO(b'{"tag_name": null}')):
            gui.SettingsApp._do_update_check(app)

        _, callback, message = app.root.after.call_args_list[0].args
        callback(message)
        app.status_var.set.assert_called_once_with("GitHub did not return a valid MoonJoy release tag.")

    def test_windows_update_downloads_installs_and_closes_gui(self):
        installer = updater.WindowsInstaller("https://github.com/installer", 3, "a" * 64)
        app = Mock()
        app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        with (
            patch.object(gui.sys, "platform", "win32"),
            patch.object(gui, "get_latest_release", return_value=updater.Release("99.1.0", installer)),
            patch.object(gui.messagebox, "askyesno", return_value=True),
            patch.object(gui, "download_windows_installer", return_value="verified.msi") as download,
            patch.object(gui, "install_windows_update") as install,
            patch("threading.Thread") as thread,
            patch.object(gui.webbrowser, "open") as browser,
        ):
            thread.side_effect = lambda *, target, daemon: Mock(start=target)
            gui.SettingsApp._do_update_check(app)
        download.assert_called_once_with(installer)
        install.assert_called_once_with("verified.msi", installer)
        app.root.destroy.assert_called_once()
        browser.assert_not_called()

    def test_download_rejects_wrong_digest_and_removes_staging(self):
        payload = b"inert test installer"
        response = io.BytesIO(payload)
        response.geturl = lambda: "https://release-assets.githubusercontent.com/test"
        with TemporaryDirectory() as directory:
            staging = os.path.join(directory, "update")
            os.mkdir(staging)
            with (
                patch.object(updater.tempfile, "mkdtemp", return_value=staging),
                patch.object(updater, "urlopen", return_value=response),
            ):
                with self.assertRaisesRegex(updater.UpdateError, "verification failed"):
                    updater.download_windows_installer(updater.WindowsInstaller("https://github.com/test", len(payload), "0" * 64))
            self.assertFalse(os.path.exists(staging))

    def test_windows_download_failure_is_visible_and_keeps_gui_open(self):
        app = Mock()
        app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        installer = updater.WindowsInstaller("https://github.com/test", 3, "a" * 64)
        with (
            patch.object(gui.sys, "platform", "win32"),
            patch.object(gui, "get_latest_release", return_value=updater.Release("99.1.0", installer)),
            patch.object(gui.messagebox, "askyesno", return_value=True),
            patch.object(gui.messagebox, "showerror") as show_error,
            patch.object(gui, "download_windows_installer", side_effect=updater.UpdateError("Verification failed")),
            patch.object(gui, "install_windows_update") as install,
            patch("threading.Thread") as thread,
        ):
            thread.side_effect = lambda *, target, daemon: Mock(start=target)
            gui.SettingsApp._do_update_check(app)
        show_error.assert_called_once_with("Update Failed", "Verification failed")
        install.assert_not_called()
        app.root.destroy.assert_not_called()
        self.assertFalse(app._update_busy)

    def test_verified_installer_uses_system_msiexec_without_shell(self):
        payload = b"inert test installer"
        digest = hashlib.sha256(payload).hexdigest()
        with TemporaryDirectory() as directory:
            path = os.path.join(directory, "MoonJoy.msi")
            with open(path, "wb") as handle:
                handle.write(payload)
            with (
                patch.object(updater.sys, "platform", "win32"),
                patch.object(updater, "_windows_installer_executable", return_value=r"C:\Windows\System32\msiexec.exe"),
                patch.object(updater.subprocess, "Popen") as launch,
            ):
                updater.install_windows_update(path, updater.WindowsInstaller("https://github.com/test", len(payload), digest))
                launch.assert_called_once_with([r"C:\Windows\System32\msiexec.exe", "/i", path, "/norestart"], close_fds=True)
                with open(path, "ab") as handle:
                    handle.write(b"changed")
                with self.assertRaisesRegex(updater.UpdateError, "changed"):
                    updater.install_windows_update(path, updater.WindowsInstaller("https://github.com/test", len(payload), digest))
                self.assertEqual(launch.call_count, 1)
