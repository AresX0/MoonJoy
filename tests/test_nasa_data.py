import unittest
from datetime import date
from unittest.mock import patch

from moonjoy import nasa_data


class OverlayTests(unittest.TestCase):
    def test_default_shows_every_launch_in_order(self):
        events = [nasa_data.LaunchEvent(f"Launch {n}", "2027") for n in range(18)]
        with patch.object(nasa_data, "get_nasa_data", return_value=([], events)):
            lines = nasa_data.get_overlay_lines()

        self.assertIn(f"NASA schedule as of {nasa_data.SCHEDULE_CHECKED}", lines)
        self.assertEqual(
            [line.strip() for line in lines if line.startswith("  Launch ")],
            [event.name for event in events],
        )

    def test_preview_can_limit_launches(self):
        events = [
            nasa_data.LaunchEvent("First launch", "Under Review"),
            nasa_data.LaunchEvent("Second launch", "2027"),
        ]
        with patch.object(nasa_data, "get_nasa_data", return_value=([], events)):
            lines = nasa_data.get_overlay_lines(max_lines=1)

        self.assertIn("▸ Under Review", lines)
        self.assertIn("  First launch", lines)
        self.assertNotIn("  Second launch", lines)

    def test_wallpaper_filters_history_and_expired_windows(self):
        on_last_day = nasa_data.get_wallpaper_overlay_lines(today=date(2026, 12, 31))
        after_last_day = nasa_data.get_wallpaper_overlay_lines(today=date(2027, 1, 1))

        self.assertIn("  JAXA HTV-X2", on_last_day)
        self.assertNotIn("  JAXA HTV-X2", after_last_day)
        self.assertEqual(len([line for line in after_last_day if line.startswith("▸ ")]), 10)
        self.assertIn("  Artemis III", after_last_day)
        self.assertIn("  Artemis IV", after_last_day)
        self.assertIn("  Artemis V", after_last_day)
        self.assertIn("▸ Under Review", after_last_day)
        self.assertFalse(any("[Completed]" in line for line in after_last_day))
        self.assertIn("✓ Artemis II  [Completed]", nasa_data.get_overlay_lines())
