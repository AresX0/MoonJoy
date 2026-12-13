import json
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from moonjoy import launch_catalog, nasa_schedule
from moonjoy.nasa_data import LaunchEvent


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

MANIFEST_PAGE = """
<h2 class="page-heading-md">Discover More</h2>
<div class="wp-block-nasa-blocks-featured-link">
  <div>
    <h2 class="page-heading-md"><span>JPSS</span>-4</h2>
    <a href="https://science.nasa.gov/mission/jpss/" class="button-primary">Learn More</a>
  </div>
</div>
"""

CATALOG_URL = "https://ll.thespacedevs.com/2.3.0/launches/00000000-0000-0000-0000-000000000001/"


def _catalog_row(number, name, precision, net="2027-08-31T00:00:00Z", status=2, window_end=None, provider="SpaceX"):
    return {
        "id": f"00000000-0000-0000-0000-{number:012d}", "name": name, "net": net,
        "net_precision": {"id": precision}, "status": {"id": status}, "window_end": window_end,
        "launch_service_provider": {"id": 121, "name": provider},
    }


@patch.object(nasa_schedule, "_fetch_manifest", return_value=nasa_schedule._Schedule(
    date(2026, 12, 12), nasa_schedule._parse_manifest(MANIFEST_PAGE),
))
@patch.object(nasa_schedule, "_fetch_catalog", return_value=nasa_schedule._Schedule(date(2026, 12, 12), []))
class ScheduleTests(unittest.TestCase):
    def test_parses_only_upcoming_cards_and_preserves_nasa_dates(self, _catalog, _manifest):
        events = nasa_schedule._parse_schedule(NASA_PAGE)
        self.assertEqual(
            [(event.name, event.date, event.last_day) for event in events],
            [
                ("Artemis IV & Science", "Feb. 29, 2028 8:00 am", date(2028, 2, 29)),
                ("Lunar mission", "February 2028", date(2028, 2, 29)),
                ("Pending mission", "Under Review", None),
            ],
        )

    def test_rejects_truncated_upcoming_list(self, _catalog, _manifest):
        with self.assertRaisesRegex(ValueError, "missing or incomplete"):
            nasa_schedule._parse_schedule(NASA_PAGE.split("</ul>")[0])

    def test_offline_restart_keeps_last_valid_schedule_and_filters_expired_dates(self, _catalog, _manifest):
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

    def test_malformed_refresh_keeps_valid_schedule_and_retries(self, _catalog, _manifest):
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

    def test_source_failure_does_not_erase_other_sources_and_fresh_catalog_cache_survives_restart(
        self, catalog, manifest,
    ):
        calendar = nasa_schedule._Schedule(date(2026, 12, 13), nasa_schedule._parse_schedule(NASA_PAGE))
        catalog.return_value = nasa_schedule._Schedule(date(2026, 12, 13), [
            LaunchEvent("Electron | Sample overseas launch", "2099", url=CATALOG_URL,
                        expires_at=datetime(2100, 1, 1, tzinfo=UTC), provider="Rocket Lab"),
        ])
        manifest.side_effect = [manifest.return_value, OSError("offline")]
        with (
            TemporaryDirectory() as directory,
            patch.object(nasa_schedule, "_config_path", return_value=str(Path(directory) / "config.json")),
            patch.object(nasa_schedule, "_fetch_schedule", side_effect=[OSError("offline"), calendar]),
        ):
            with self.assertLogs("moonjoy.nasa_schedule", level="WARNING"):
                initial = nasa_schedule.WallpaperSchedule().overlay_lines()
            with self.assertLogs("moonjoy.nasa_schedule", level="WARNING"):
                restarted = nasa_schedule.WallpaperSchedule()
                lines = restarted.overlay_lines()
            self.assertEqual(restarted._catalog.schedule, catalog.return_value)

        catalog.assert_called_once()
        self.assertIn("  JPSS-4", initial)
        self.assertIn("  JPSS-4", lines)
        self.assertIn("  Electron | Sample overseas launch", lines)
        self.assertIn("NASA schedule as of 2026-12-13", lines)
        self.assertIn("U.S. providers: The Space Devs / Launch Library 2 (2026-12-13)", lines)

    def test_hidden_companies_from_settings_are_removed_and_cache_lists_companies(self, catalog, _manifest):
        url = "https://ll.thespacedevs.com/2.3.0/launches/00000000-0000-0000-0000-00000000000{}/"
        catalog.return_value = nasa_schedule._Schedule(date(2026, 12, 13), [
            LaunchEvent("Falcon 9 | Starlink Group 1", "2099", url=url.format(1), provider="SpaceX"),
            LaunchEvent("Falcon 9 | Crew flight", "2099", url=url.format(2), provider="SpaceX"),
            LaunchEvent("New Glenn | Sample", "2099", url=url.format(3), provider="Blue Origin"),
        ])
        with TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            config_path.write_text(json.dumps({"hidden_launch_companies": ["Starlink", "Blue Origin"]}))
            with (
                patch.object(nasa_schedule, "_config_path", return_value=str(config_path)),
                patch.object(nasa_schedule, "_fetch_schedule", side_effect=OSError("offline")),
                self.assertLogs("moonjoy.nasa_schedule", level="WARNING"),
            ):
                lines = nasa_schedule.WallpaperSchedule().overlay_lines()
                companies = nasa_schedule.catalog_companies()

        self.assertIn("  Falcon 9 | Crew flight", lines)
        self.assertNotIn("  Falcon 9 | Starlink Group 1", lines)
        self.assertNotIn("  New Glenn | Sample", lines)
        self.assertIn("  JPSS-4", lines)
        self.assertEqual(companies, ["Blue Origin", "SpaceX", "Starlink"])


class AdditionalSourceTests(unittest.TestCase):
    def test_manifest_reads_mission_cards_without_inventing_dates(self):
        launches = nasa_schedule._parse_manifest(MANIFEST_PAGE)
        self.assertEqual(launches, [
            LaunchEvent("JPSS-4", "Date pending", url="https://science.nasa.gov/mission/jpss/"),
        ])
        with self.assertRaisesRegex(ValueError, "missing or incomplete"):
            nasa_schedule._parse_manifest(MANIFEST_PAGE.rsplit("</div>", 1)[0])

    def test_catalog_joins_all_provider_pages_and_excludes_launched_flights(self):
        calls = []

        def download(url):
            parts = urlsplit(url)
            self.assertEqual(parts.netloc, "ll.thespacedevs.com")
            args = parse_qs(parts.query)
            offset = int(args["offset"][0])
            calls.append((parts.path, offset))
            if parts.path.endswith("/agencies/"):
                self.assertEqual(args["country_code"], ["USA"])
                rows = [{"id": 121}, {"id": 124}, {"id": 147}]
            else:
                self.assertEqual(args["lsp__id"], ["121,124,147"])
                self.assertEqual(args["hide_recent_previous"], ["true"])
                self.assertEqual(args["mode"], ["normal"])
                rows = [
                    _catalog_row(1, "Electron | NZ launch", 1, status=1, window_end="2027-08-31T01:00:00Z",
                                 provider="Rocket Lab"),
                    _catalog_row(2, "Flight already launched", 5, status=6),
                    _catalog_row(3, "Successful flight", 5, status=3),
                    _catalog_row(4, "Falcon 9 | Later launch", 7),
                ]
            return json.dumps({
                "count": len(rows),
                "next": "https://example.invalid/not-followed" if len(rows) > offset + 2 else None,
                "results": rows[offset:offset + 2],
            }).encode()

        with patch.object(launch_catalog, "_PAGE_SIZE", 2):
            launches = launch_catalog.fetch_us_launches(download)
        self.assertEqual([offset for _, offset in calls], [0, 2, 0, 2])
        self.assertEqual([(event.name, event.date, event.expires_at, event.provider) for event in launches], [
            ("Electron | NZ launch", "NET August 31, 2027 00:00 UTC", datetime(2027, 8, 31, 1, tzinfo=UTC), "Rocket Lab"),
            ("Falcon 9 | Later launch", "August 2027", datetime(2027, 9, 1, tzinfo=UTC), "SpaceX"),
        ])

    def test_catalog_keeps_the_quarter_instead_of_displaying_the_placeholder_day(self):
        label, expiry = launch_catalog._timing(_catalog_row(1, "TSIS-2", 8, net="2027-03-31T00:00:00Z"))
        self.assertEqual(label, "Q1 2027")
        self.assertEqual(expiry, datetime(2027, 4, 1, tzinfo=UTC))

    def test_known_overlap_borrows_timing_without_collapsing_distinct_flights(self):
        manifest = nasa_schedule._parse_manifest(MANIFEST_PAGE)
        expiry = datetime(2028, 1, 1, tzinfo=UTC)
        catalog = [
            LaunchEvent("Falcon 9 Block 5 | JPSS 4 (Joint Polar Satellite System spacecraft No. 4)",
                        "December 2027", expires_at=expiry),
            LaunchEvent("Falcon 9 | JPSS 3", "2028"),
            LaunchEvent("Falcon 9 | Recurring flight", "2027"),
            LaunchEvent("Falcon 9 | Recurring flight", "2028"),
        ]
        baseline = manifest + [LaunchEvent("Recurring flight", "2028")]
        merged = nasa_schedule._merge_launches(baseline, catalog)
        self.assertEqual([(event.name, event.date) for event in merged], [
            ("JPSS-4", "December 2027"),
            ("Recurring flight", "2028"),
            ("Falcon 9 | JPSS 3", "2028"),
            ("Falcon 9 | Recurring flight", "2027"),
            ("Falcon 9 | Recurring flight", "2028"),
        ])
        self.assertEqual(merged[0].expires_at, expiry)
