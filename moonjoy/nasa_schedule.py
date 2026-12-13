"""Refresh the wallpaper's upcoming launch schedule from NASA."""

import json
import logging
import os
import re
import tempfile
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic
from urllib.request import HTTPRedirectHandler, Request, build_opener

from moonjoy.config import _config_path
from moonjoy.nasa_data import LaunchEvent, get_wallpaper_overlay_lines

SCHEDULE_URL = "https://www.nasa.gov/event-type/launch-schedule/"
REFRESH_SECONDS = 3600
RETRY_SECONDS = 900
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 512 * 1024

_LOG = logging.getLogger(__name__)
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH_NUMBERS = {
    spelling: number
    for number, name in enumerate(_MONTHS, 1)
    for spelling in (name.lower(), name[:3].lower())
}
_MONTH_NUMBERS["sept"] = 9
_DATE_PATTERN = re.compile(
    rf"\b({'|'.join(_MONTH_NUMBERS)})\.?(?:\s+(\d{{1,2}}),?)?\s+(\d{{4}})\b",
    re.IGNORECASE | re.ASCII,
)


@dataclass
class _Schedule:
    checked_on: date
    launches: list[LaunchEvent]


def _last_day(label: str) -> date | None:
    matches = list(_DATE_PATTERN.finditer(label))
    if matches:
        month_name, day, year_label = matches[-1].groups()
        year, month = int(year_label), _MONTH_NUMBERS[month_name.lower()]
        return date(year, month, int(day) if day else monthrange(year, month)[1])

    years = re.findall(r"\b[1-9][0-9]{3}\b", label)
    return date(int(years[-1]), 12, 31) if years else None


def _launch_event(name: object, label: object, url: object) -> LaunchEvent:
    if (
        not isinstance(name, str) or not 1 <= len(name) <= 180 or not name.isprintable()
        or not isinstance(label, str) or not 1 <= len(label) <= 120 or not label.isprintable()
        or not isinstance(url, str)
        or not re.fullmatch(r"https://www\.nasa\.gov/event/[a-z0-9-]+/", url)
    ):
        raise ValueError("Invalid NASA launch entry")
    return LaunchEvent(name=name, date=label, url=url, last_day=_last_day(label))


class _ScheduleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.launches: list[LaunchEvent] = []
        self.complete = False
        self._list_depth = 0
        self._card: dict[str, str] | None = None
        self._capture: tuple[str, str] | None = None
        self._capture_depth = 0
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.complete:
            return
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "ul" and (self._list_depth or "hds-event-items" in classes):
            self._list_depth += 1
        if not self._list_depth:
            return
        if tag == "a" and "hds-event-item" in classes:
            if self._card is not None:
                raise ValueError("Unclosed NASA launch card")
            self._card = {"url": attributes.get("href") or ""}
        if self._card is None:
            return
        if self._capture is not None:
            if tag == self._capture[0]:
                self._capture_depth += 1
            return
        for field in ("title", "date", "time"):
            if f"hds-event-{field}" in classes:
                self._capture = (tag, field)
                self._capture_depth = 1
                self._text = []
                break

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture is not None and tag == self._capture[0]:
            self._capture_depth -= 1
            if not self._capture_depth and self._card is not None:
                self._card[self._capture[1]] = " ".join("".join(self._text).split())
                self._capture = None
        if tag == "li" and self._list_depth == 1 and self._card is not None:
            if self._capture is not None:
                raise ValueError("Incomplete date or title in NASA launch card")
            label = self._card.get("date", "")
            if label and self._card.get("time"):
                label += f" {self._card['time']}"
            self.launches.append(_launch_event(self._card.get("title"), label, self._card["url"]))
            self._card = None
        if tag == "ul" and self._list_depth:
            self._list_depth -= 1
            if not self._list_depth:
                self.complete = self._card is None


def _parse_schedule(html: str) -> list[LaunchEvent]:
    parser = _ScheduleParser()
    parser.feed(html)
    parser.close()
    if not parser.complete or not parser.launches:
        raise ValueError("NASA's upcoming launch list was missing or incomplete")
    return parser.launches


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def _fetch_schedule() -> _Schedule:
    request = Request(SCHEDULE_URL, headers={"User-Agent": "MoonJoy wallpaper schedule"})
    with build_opener(_NoRedirect()).open(request, timeout=5) as response:
        body = response.read(MAX_PAGE_BYTES + 1)
    if len(body) > MAX_PAGE_BYTES:
        raise ValueError("NASA launch schedule exceeded the size limit")
    return _Schedule(date.today(), _parse_schedule(body.decode("utf-8")))


def _load_cache(path: Path) -> _Schedule | None:
    try:
        with path.open("rb") as handle:
            body = handle.read(MAX_CACHE_BYTES + 1)
        if len(body) > MAX_CACHE_BYTES:
            raise ValueError("NASA launch cache exceeded the size limit")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("checked_on"), str):
            raise ValueError("Invalid NASA launch cache metadata")
        rows = data.get("launches")
        if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Invalid NASA launch cache entries")
        launches = [_launch_event(row.get("name"), row.get("date"), row.get("url")) for row in rows]
        return _Schedule(date.fromisoformat(data["checked_on"]), launches)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        _LOG.warning("Could not read the cached NASA launch schedule: %s", exc)
        return None


def _save_cache(path: Path, schedule: _Schedule) -> None:
    data = {
        "checked_on": schedule.checked_on.isoformat(),
        "launches": [{"name": event.name, "date": event.date, "url": event.url} for event in schedule.launches],
    }
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temp_path, path)
    except OSError as exc:
        _LOG.warning("Could not save the NASA launch schedule: %s", exc)
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                _LOG.warning("Could not remove the temporary NASA schedule file: %s", cleanup_error)


class WallpaperSchedule:
    """Keep the last successful schedule and retry when NASA is unavailable."""

    def __init__(self) -> None:
        self._cache_path = Path(_config_path()).with_name("nasa_launch_schedule.json")
        self._schedule = _load_cache(self._cache_path)
        self._next_refresh = 0.0

    def overlay_lines(self) -> list[str]:
        if monotonic() >= self._next_refresh:
            try:
                self._schedule = _fetch_schedule()
            except (OSError, HTTPException, ValueError) as exc:
                _LOG.warning("Could not refresh the NASA launch schedule: %s", exc)
                self._next_refresh = monotonic() + RETRY_SECONDS
            else:
                self._next_refresh = monotonic() + REFRESH_SECONDS
                _save_cache(self._cache_path, self._schedule)

        if self._schedule is None:
            return get_wallpaper_overlay_lines()
        return get_wallpaper_overlay_lines(self._schedule.launches, checked=self._schedule.checked_on.isoformat())
