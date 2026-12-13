import unittest
from datetime import UTC, date, datetime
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
        self.assertEqual(len([line for line in after_last_day if line.startswith("▸ ")]), 7)
        self.assertLess(after_last_day.index("◇ Artemis III  [Upcoming]"), after_last_day.index("═══ UPCOMING LAUNCHES ═══"))
        self.assertFalse(any(line.strip() in {"Artemis III", "Artemis IV", "Artemis V"} for line in after_last_day))
        self.assertIn("▸ Under Review", after_last_day)
        completed = [line for line in after_last_day if "[Completed]" in line]
        self.assertEqual(completed, ["✓ Artemis I  [Completed]", "✓ Artemis II  [Completed]"])
        self.assertIn("✓ Artemis II  [Completed]", nasa_data.get_overlay_lines())

    def test_artemis_missions_are_first_and_not_duplicated_in_schedule(self):
        events = [
            nasa_data.LaunchEvent("Other launch", "2027"),
            nasa_data.LaunchEvent("Artemis III", "2027"),
        ]
        lines = nasa_data.get_wallpaper_overlay_lines(events, today=date(2026, 12, 12))

        self.assertEqual(
            [line for line in lines if line.startswith(("✓ Artemis", "◇ Artemis"))],
            [
                "✓ Artemis I  [Completed]",
                "✓ Artemis II  [Completed]",
                "◇ Artemis III  [Upcoming]",
                "◇ Artemis IV  [Upcoming]",
                "◇ Artemis V  [Upcoming]",
            ],
        )
        self.assertLess(lines.index("◇ Artemis V  [Upcoming]"), lines.index("═══ UPCOMING LAUNCHES ═══"))
        self.assertIn("  Other launch", lines)
        self.assertNotIn("  Artemis III", lines)
        self.assertEqual(sum("[Completed]" in line for line in lines), 2)

    def test_catalog_artemis_missions_stay_first_and_lifted_off_launches_disappear(self):
        now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
        events = [
            nasa_data.LaunchEvent("SLS Block 1 | Artemis III", "2027"),
            nasa_data.LaunchEvent("SLS Block 1B | Artemis VI", "2029"),
            nasa_data.LaunchEvent("Falcon 9 | Latest flight", "Today", expires_at=now),
            nasa_data.LaunchEvent("Falcon 9 | Next flight", "2027"),
        ]
        lines = nasa_data.get_wallpaper_overlay_lines(events, now=now)

        self.assertLess(lines.index("◇ Artemis VI  [Upcoming]"), lines.index("═══ UPCOMING LAUNCHES ═══"))
        self.assertFalse(any("SLS Block" in line for line in lines))
        self.assertNotIn("  Falcon 9 | Latest flight", lines)
        self.assertIn("  Falcon 9 | Next flight", lines)

    def test_non_artemis_launches_are_chronological_with_undated_last(self):
        now = datetime(2026, 12, 13, tzinfo=UTC)
        events = [
            nasa_data.LaunchEvent("Undated", "Date pending"),
            nasa_data.LaunchEvent("Year", "2027"),
            nasa_data.LaunchEvent("Review", "Under Review"),
            nasa_data.LaunchEvent("Afternoon", "NET January 5, 2027 14:00 UTC"),
            nasa_data.LaunchEvent("Morning", "NET January 5, 2027 around 09:00 UTC"),
            nasa_data.LaunchEvent("Artemis III", "2027"),
            nasa_data.LaunchEvent("Early", "Early 2027"),
            nasa_data.LaunchEvent("Month", "NET December 2026"),
            nasa_data.LaunchEvent("Quarter", "Q2 2027"),
        ]
        lines = nasa_data.get_wallpaper_overlay_lines(events, now=now, today=date(2026, 12, 13))
        names = [line.strip() for line in lines[lines.index("═══ UPCOMING LAUNCHES ═══"):] if line.startswith("  ")]

        self.assertEqual(names, ["Month", "Morning", "Afternoon", "Early", "Quarter", "Year", "Undated", "Review"])
