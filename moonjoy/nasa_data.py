"""Bundled NASA mission data and launch schedule, available offline."""

import re
from calendar import monthrange
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from datetime import date as CalendarDate

# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class Mission:
    name: str
    status: str = ""          # "Completed", "Active", "Upcoming"
    mission_type: str = ""    # e.g. "Crewed Lunar Flyby"
    launch_date: str = ""
    duration: str = ""
    splashdown: str = ""
    description: str = ""
    url: str = ""

@dataclass
class LaunchEvent:
    name: str
    date: str = ""            # "NET April 2026", "2027", etc.
    description: str = ""
    url: str = ""
    last_day: CalendarDate | None = None
    expires_at: datetime | None = None
    provider: str = ""        # Launch company; empty for NASA-published entries


def launch_company(event: LaunchEvent) -> str:
    """Return the show/hide group for a launch; Starlink is separate from other SpaceX flights."""
    if event.provider == "SpaceX" and "starlink" in event.name.casefold():
        return "Starlink"
    return event.provider

# ── Bundled data ──────────────────────────────────────────────────────────────

ARTEMIS_MISSIONS: list[dict] = [
    {
        "name": "Artemis I",
        "status": "Completed",
        "mission_type": "Uncrewed Lunar Flight Test",
        "launch_date": "Nov. 16, 2022",
        "duration": "25 days, 10 hours, 53 minutes",
        "splashdown": "Dec. 11, 2022",
        "description": "First integrated flight test of SLS and Orion. Traveled 1.4 million miles. Re-entry speed: 24,581 mph (Mach 32).",
        "url": "https://www.nasa.gov/mission/artemis-i/",
    },
    {
        "name": "Artemis II",
        "status": "Completed",
        "mission_type": "Crewed Lunar Flyby",
        "launch_date": "April 1, 2026",
        "duration": "9 days, 1 hour, 32 minutes",
        "splashdown": "April 10, 2026",
        "description": "First crewed Artemis flight. Four astronauts ventured around the Moon, demonstrating capabilities for deep space missions.",
        "url": "https://www.nasa.gov/mission/artemis-ii/",
    },
    {
        "name": "Artemis III",
        "status": "Upcoming",
        "mission_type": "Rendezvous & Docking in LEO",
        "launch_date": "2027",
        "duration": "",
        "splashdown": "",
        "description": "LEO demonstration testing Orion rendezvous and docking with commercial landers from SpaceX and/or Blue Origin.",
        "url": "https://www.nasa.gov/mission/artemis-iii/",
    },
    {
        "name": "Artemis IV",
        "status": "Upcoming",
        "mission_type": "First Lunar Landing",
        "launch_date": "Early 2028",
        "duration": "",
        "splashdown": "",
        "description": "First Artemis crewed lunar landing. Crew will transfer from Orion to a commercial lander for transport to the lunar surface.",
        "url": "https://www.nasa.gov/event/artemis-iv/",
    },
    {
        "name": "Artemis V",
        "status": "Upcoming",
        "mission_type": "Lunar Surface Mission",
        "launch_date": "Late 2028",
        "duration": "",
        "splashdown": "",
        "description": "Lunar surface mission using standardized SLS configuration. Expected to begin construction of a Moon base.",
        "url": "https://www.nasa.gov/event/artemis-v/",
    },
]

SCHEDULE_CHECKED = "Dec. 12, 2026"
# Keep year-level estimates through the end of the stated year. Undated entries do not expire.
# https://www.nasa.gov/event-type/launch-schedule/
UPCOMING_LAUNCHES: list[dict] = [
    {"name": "JAXA HTV-X2", "date": "2026", "last_day": CalendarDate(2026, 12, 31), "url": "https://www.nasa.gov/event/jaxa-htv-x2/"},
    {"name": "NASA’s Boeing Starliner-1", "date": "Under Review", "url": "https://www.nasa.gov/event/nasas-boeing-starliner-1/"},
    {"name": "Moon Base: Voyager Griffin-1", "date": "Early 2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/clps-flight-astrobotics-griffin-mission-one/"},
    {"name": "Moon Base: Intuitive Machines IM-3", "date": "Early 2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/clps-flight-intuitive-machines-im-3/"},
    {"name": "Artemis III", "date": "2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/artemis-iii-launch/"},
    {"name": "Moon Base: Intuitive Machines IM-4", "date": "2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/clps-flight-intuitive-machines-im-4-2/"},
    {"name": "Moon Base: Firefly Aerospace Blue Ghost Mission 2", "date": "2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/clps-flight-firefly-aerospaces-blue-ghost-mission-2/"},
    {"name": "Moon Base: Blue Origin Blue Moon Mark 1", "date": "2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/clps-flight-blue-origins-blue-moon-mark-1/"},
    {"name": "SunRISE", "date": "2027", "last_day": CalendarDate(2027, 12, 31), "url": "https://www.nasa.gov/event/sunrise/"},
    {"name": "Artemis IV", "date": "2028", "last_day": CalendarDate(2028, 12, 31), "url": "https://www.nasa.gov/event/artemis-iv/"},
    {"name": "Artemis V", "date": "2028", "last_day": CalendarDate(2028, 12, 31), "url": "https://www.nasa.gov/event/artemis-v/"},
]

def get_nasa_data() -> tuple[list[Mission], list[LaunchEvent]]:
    """Return fresh objects for the bundled Artemis and launch data."""
    missions = [Mission(**m) for m in ARTEMIS_MISSIONS]
    launches = [LaunchEvent(**event) for event in UPCOMING_LAUNCHES]
    return missions, launches


def get_wallpaper_overlay_lines(
    launches: Sequence[LaunchEvent] | None = None,
    *,
    checked: str = SCHEDULE_CHECKED,
    today: CalendarDate | None = None,
    now: datetime | None = None,
    sources: Sequence[str] = (),
    hidden_companies: Collection[str] = (),
) -> list[str]:
    """Return Artemis mission status first, then current non-Artemis launches."""
    missions, bundled_launches = get_nasa_data()
    if launches is None:
        launches = bundled_launches
    today = CalendarDate.today() if today is None else today
    now = datetime.now(UTC) if now is None else now
    upcoming = [
        event for event in launches
        if (event.last_day is None or today <= event.last_day)
        and (event.expires_at is None or now < event.expires_at)
    ]
    by_name = {mission.name: mission for mission in missions}
    general_launches = []
    updated = set()
    for event in upcoming:
        name = _artemis_name(event.name)
        if name is None:
            if launch_company(event) not in hidden_companies:
                general_launches.append(event)
        elif name not in updated:
            mission = by_name.get(name)
            if mission is None:
                by_name[name] = Mission(name, status="Upcoming", launch_date=event.date)
            elif mission.status == "Upcoming":
                by_name[name] = replace(mission, launch_date=event.date)
            updated.add(name)

    general_launches.sort(key=lambda event: _chronological_key(event.date))
    lines = _artemis_overlay_lines(list(by_name.values()))
    if general_launches:
        lines.extend(_launch_overlay_lines(general_launches, checked, sources))
    return lines


def get_overlay_lines(max_lines: int | None = None) -> list[str]:
    """Return the screensaver's mission history and launch schedule."""
    missions, launches = get_nasa_data()

    lines = _artemis_overlay_lines(missions)
    launches = [event for event in launches if _artemis_name(event.name) is None]
    if max_lines is not None:
        launches = launches[:max(0, max_lines)]
    return lines + _launch_overlay_lines(launches)


_ARTEMIS_HEADER = "═══ ARTEMIS PROGRAM ═══"


def split_pinned_lines(lines: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split overlay lines into the Artemis section, which stays on screen, and the scrolling rest."""
    if not lines or lines[0] != _ARTEMIS_HEADER:
        return [], list(lines)
    end = next((i for i in range(1, len(lines)) if lines[i].startswith("═══")), len(lines))
    return list(lines[:end]), list(lines[end:])


def _artemis_overlay_lines(missions: list[Mission]) -> list[str]:
    lines = [_ARTEMIS_HEADER, ""]
    for mission in missions:
        status_icon = {"Completed": "✓", "Active": "●", "Upcoming": "◇"}.get(mission.status, "?")
        lines.append(f"{status_icon} {mission.name}  [{mission.status}]")
        if mission.launch_date:
            lines.append(f"    Launch: {mission.launch_date}")
        if mission.duration:
            lines.append(f"    Duration: {mission.duration}")
        if mission.mission_type:
            lines.append(f"    Type: {mission.mission_type}")
        lines.append("")
    return lines


def _artemis_name(name: str) -> str | None:
    payload = name.split(" | ", 1)[-1]
    match = re.fullmatch(r"Artemis ([IVXLCDM]+|[1-9][0-9]*)(?: Launch)?", payload, re.IGNORECASE)
    if match is None:
        return None
    number = match[1].upper()
    number = dict(zip("12345", ("I", "II", "III", "IV", "V"))).get(number, number)
    return f"Artemis {number}"


_MONTH_NAMES = "january february march april may june july august september october november december".split()
_MONTH_LOOKUP = {spelling: n for n, name in enumerate(_MONTH_NAMES, 1) for spelling in (name, name[:3])}
_MONTH_LOOKUP["sept"] = 9
_MONTH_RE = "|".join(sorted(_MONTH_LOOKUP, key=len, reverse=True))
_DAY_RE = re.compile(
    rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})(?:\s+(?:around\s+)?(\d{{2}}):(\d{{2}})(?::(\d{{2}}))?)?",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{4}})\b", re.IGNORECASE)
_PERIOD_RE = re.compile(r"\b(q[1-4]|first half of|second half of|early|mid|late|spring|summer|fall|autumn)\s+(\d{4})\b", re.IGNORECASE)
_PERIOD_MONTHS = {
    "q1": (1, 3), "q2": (4, 6), "q3": (7, 9), "q4": (10, 12),
    "first half of": (1, 6), "second half of": (7, 12),
    "early": (1, 4), "mid": (5, 8), "late": (9, 12),
    "spring": (3, 5), "summer": (6, 8), "fall": (9, 11), "autumn": (9, 11),
}
_UNDATED = (datetime.max, timedelta(0))


def _chronological_key(label: str) -> tuple[datetime, timedelta]:
    """Sort by the end of a launch's window, then its width; undated labels sort last.

    Ordering by the window's end keeps a specific date ahead of a broad estimate that spans it.
    """
    if match := _DAY_RE.search(label):
        month, day, year = _MONTH_LOOKUP[match[1].lower()], int(match[2]), int(match[3])
        try:
            start = datetime(year, month, day, int(match[4] or 0), int(match[5] or 0), int(match[6] or 0))
        except ValueError:
            return _UNDATED
        return start, timedelta(0)
    if match := _MONTH_YEAR_RE.search(label):
        year, month = int(match[2]), _MONTH_LOOKUP[match[1].lower()]
        return _window(datetime(year, month, 1), _month_end(year, month))
    if match := _PERIOD_RE.search(label):
        year = int(match[2])
        first, last = _PERIOD_MONTHS[match[1].lower()]
        return _window(datetime(year, first, 1), _month_end(year, last))
    if match := re.search(r"\b([1-9][0-9]{2})0s\b", label):
        decade = int(match[1]) * 10
        return _window(datetime(decade, 1, 1), _month_end(decade + 9, 12))
    if match := re.search(r"\b([1-9][0-9]{3})\b", label):
        year = int(match[1])
        return _window(datetime(year, 1, 1), _month_end(year, 12))
    return _UNDATED


def _window(start: datetime, end: datetime) -> tuple[datetime, timedelta]:
    return end, end - start


def _month_end(year: int, month: int) -> datetime:
    return datetime(year, month, monthrange(year, month)[1], 23, 59, 59)


def _launch_overlay_lines(
    launches: list[LaunchEvent], checked: str = SCHEDULE_CHECKED, sources: Sequence[str] = (),
) -> list[str]:
    lines = ["═══ UPCOMING LAUNCHES ═══", f"NASA schedule as of {checked}", *sources, ""]
    for ev in launches:
        lines.append(f"▸ {ev.date}")
        lines.append(f"  {ev.name}")

    lines.append("")
    lines.append("── platysoft.com ──")

    return lines
