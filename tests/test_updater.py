import io
import json
import unittest
from unittest.mock import Mock, patch

from moonjoy import gui, updater


class UpdateTests(unittest.TestCase):
    def test_reads_version_and_only_opens_official_release_page(self):
        release = {"tag_name": "v99.1.0", "html_url": "https://example.com/other-release"}
        app = Mock()
        app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        with (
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

        _, callback, message = app.root.after.call_args.args
        callback(message)
        app.status_var.set.assert_called_once_with("GitHub did not return a valid MoonJoy release tag.")
