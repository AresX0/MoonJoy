import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from moonjoy import nasa_schedule


NASA_PAGE = """
<a href="https://www.nasa.gov/event/archived/" class="hds-event-item">
  <h3 class="hds-event-title">Archived event</h3>
</a>
<ul class="hds-event-items usa-list--unstyled">
  <li><a href="https://www.nasa.gov/event/artemis-iv/" class="hds-event-item">
    <span class="hds-event-date"><span class="start-date">Feb. 29, 2028</span></span>
    <span class="hds-event-time"><span class="start-time">8:00 am</span></span>
    <h3 class="hds-event-title">Artemis IV &amp; Science</h3>
    <a href="https://www.nasa.gov/event-type/launch-schedule/">Launch Schedule</a>
  </a></li>
  <li><a href="https://www.nasa.gov/event/sample-lunar-mission/" class="hds-event-item">
    <span class="hds-event-date">February 2028</span>
    <h3 class="hds-event-title">Lunar mission</h3>
  </a></li>
  <li><a href="https://www.nasa.gov/event/sample-pending/" class="hds-event-item">
    <span class="hds-event-date" data-event-start-date="2027-01-01T23:59:00-05:00">Under Review</span>
    <h3 class="hds-event-title">Pending mission</h3>
  </a></li>
</ul>
"""


class ScheduleTests(unittest.TestCase):
    def test_parses_only_upcoming_cards_and_preserves_nasa_dates(self):
        events = nasa_schedule._parse_schedule(NASA_PAGE)
        self.assertEqual(
            [(event.name, event.date, event.last_day) for event in events],
            [
                ("Artemis IV & Science", "Feb. 29, 2028 8:00 am", date(2028, 2, 29)),
                ("Lunar mission", "February 2028", date(2028, 2, 29)),
                ("Pending mission", "Under Review", None),
            ],
        )

    def test_rejects_truncated_upcoming_list(self):
        with self.assertRaisesRegex(ValueError, "missing or incomplete"):
            nasa_schedule._parse_schedule(NASA_PAGE.split("</ul>")[0])

    def test_offline_restart_keeps_last_valid_schedule_and_filters_expired_dates(self):
        html = NASA_PAGE.replace("Feb. 29, 2028", "Feb. 29, 2024")
        schedule = nasa_schedule._Schedule(date(2026, 12, 12), nasa_schedule._parse_schedule(html))
        with (
            TemporaryDirectory() as directory,
            patch.object(nasa_schedule, "_config_path", return_value=str(Path(directory) / "config.json")),
            patch.object(nasa_schedule, "_fetch_schedule", side_effect=[schedule, OSError("offline")]),
        ):
            nasa_schedule.WallpaperSchedule().overlay_lines()
            with self.assertLogs("moonjoy.nasa_schedule", level="WARNING"):
                lines = nasa_schedule.WallpaperSchedule().overlay_lines()

        self.assertIn("NASA schedule as of 2026-12-12", lines)
        self.assertNotIn("  Artemis IV & Science", lines)
        self.assertIn("  Pending mission", lines)
        self.assertNotIn("  JAXA HTV-X2", lines)

    def test_malformed_refresh_keeps_valid_schedule_and_retries(self):
        old = nasa_schedule._Schedule(date(2026, 12, 12), nasa_schedule._parse_schedule(NASA_PAGE))
        new_html = NASA_PAGE.replace("Pending mission", "Rescheduled mission")
        new = nasa_schedule._Schedule(date(2026, 12, 13), nasa_schedule._parse_schedule(new_html))
        with (
            TemporaryDirectory() as directory,
            patch.object(nasa_schedule, "_config_path", return_value=str(Path(directory) / "config.json")),
            patch.object(nasa_schedule, "monotonic", return_value=100.0) as clock,
            patch.object(nasa_schedule, "_fetch_schedule", side_effect=[old, ValueError("Missing cards"), new]) as fetch,
        ):
            source = nasa_schedule.WallpaperSchedule()
            self.assertIn("  Pending mission", source.overlay_lines())
            clock.return_value += nasa_schedule.REFRESH_SECONDS - 1
            source.overlay_lines()
            self.assertEqual(fetch.call_count, 1)

            clock.return_value += 1
            with self.assertLogs("moonjoy.nasa_schedule", level="WARNING"):
                self.assertIn("  Pending mission", source.overlay_lines())

            clock.return_value += nasa_schedule.RETRY_SECONDS
            lines = source.overlay_lines()
            self.assertIn("NASA schedule as of 2026-12-13", lines)
            self.assertIn("  Rescheduled mission", lines)
            self.assertNotIn("  Pending mission", lines)
