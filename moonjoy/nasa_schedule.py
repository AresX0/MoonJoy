"""Refresh and merge the wallpaper's upcoming launch schedules."""

import json
import logging
import os
import re
import tempfile
from calendar import monthrange
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from http.client import HTTPException
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic, time
from urllib.request import HTTPRedirectHandler, Request, build_opener

from moonjoy.config import _config_path, load_config
from moonjoy.launch_catalog import fetch_us_launches, is_provider_name
from moonjoy.nasa_data import (
    SCHEDULE_CHECKED, LaunchEvent, get_nasa_data, get_wallpaper_overlay_lines, launch_company,
)

SCHEDULE_URL = "https://www.nasa.gov/event-type/launch-schedule/"
MANIFEST_URL = "https://www.nasa.gov/launch-services-program-upcoming-missions/"
REFRESH_SECONDS = 3600
RETRY_SECONDS = 900
CATALOG_REFRESH_SECONDS = 6 * 3600
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 512 * 1024
_CALENDAR_URL = r"https://www\.nasa\.gov/event/[a-z0-9-]+/"
_MISSION_URL = r"https://(?:www|science)\.nasa\.gov/mission/[a-z0-9-]+/"
_CATALOG_URL = r"https://ll\.thespacedevs\.com/2\.3\.0/launches/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/"
_DATE_PENDING = "Date pending"
_MANIFEST_SNAPSHOT = (
    ("COSI", "https://science.nasa.gov/mission/cosi/"),
    ("Dragonfly", "https://science.nasa.gov/mission/dragonfly/"),
    ("INCUS", "https://science.nasa.gov/mission/incus/"),
    ("JPSS-4", "https://science.nasa.gov/mission/jpss/"),
    ("MUSE", "https://science.nasa.gov/mission/muse/"),
    ("NEO Surveyor", "https://science.nasa.gov/mission/neo-surveyor/"),
    ("Space Reactor-1 Freedom", "https://www.nasa.gov/mission/space-reactor-1-freedom/"),
    ("Starburst", "https://science.nasa.gov/mission/starburst/"),
    ("TSIS-2", "https://science.nasa.gov/mission/tsis-2/"),
)
# Match known cross-source names without merging other flights with similar names.
_MISSION_ALIASES = {
    "cosi compton spectrometer and imager": "cosi",
    "jpss 4 joint polar satellite system spacecraft no 4": "jpss 4",
    "moon base voyager griffin 1": "griffin mission one",
    "nasa s boeing starliner 1": "starliner 1",
}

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


def _launch_event(
    name: object, label: object, url: object, url_pattern: str = _CALENDAR_URL,
) -> LaunchEvent:
    if (
        not isinstance(name, str) or not 1 <= len(name) <= 240 or not name.isprintable()
        or not isinstance(label, str) or not 1 <= len(label) <= 120 or not label.isprintable()
        or not isinstance(url, str)
        or not re.fullmatch(url_pattern, url)
    ):
        raise ValueError("Invalid launch schedule entry")
    return LaunchEvent(name=name, date=label, url=url, last_day=_last_day(label) if url_pattern == _CALENDAR_URL else None)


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


class _ManifestParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.launches: list[LaunchEvent] = []
        self.depth = 0
        self._heading: str | None = None
        self._text: list[str] = []
        self._url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "div" and (self.depth or "wp-block-nasa-blocks-featured-link" in classes):
            if self.depth == 0:
                self._text = []
                self._url = None
            self.depth += 1
        if not self.depth:
            return
        if tag in {"h2", "h3"} and "page-heading-md" in classes:
            self._heading = tag
        elif tag == "a" and "button-primary" in classes and self._url is None:
            self._url = attributes.get("href")

    def handle_data(self, data: str) -> None:
        if self._heading is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._heading:
            self._heading = None
        if tag == "div" and self.depth:
            self.depth -= 1
            if not self.depth:
                if self._heading is not None:
                    raise ValueError("Unclosed NASA mission heading")
                title = " ".join("".join(self._text).split())
                self.launches.append(_launch_event(title, _DATE_PENDING, self._url, _MISSION_URL))


def _parse_manifest(html: str) -> list[LaunchEvent]:
    parser = _ManifestParser()
    parser.feed(html)
    parser.close()
    if parser.depth or not parser.launches:
        raise ValueError("NASA's Launch Services Program manifest was missing or incomplete")
    return parser.launches


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def _download(url: str, timeout: int = 5) -> bytes:
    request = Request(url, headers={"User-Agent": "MoonJoy wallpaper schedule (https://platysoft.com/moonjoy.html)"})
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        body = response.read(MAX_PAGE_BYTES + 1)
    if len(body) > MAX_PAGE_BYTES:
        raise ValueError("Launch schedule response exceeded the size limit")
    return body


def _fetch_schedule() -> _Schedule:
    return _Schedule(date.today(), _parse_schedule(_download(SCHEDULE_URL).decode("utf-8")))


def _fetch_manifest() -> _Schedule:
    return _Schedule(date.today(), _parse_manifest(_download(MANIFEST_URL).decode("utf-8")))


def _fetch_catalog() -> _Schedule:
    return _Schedule(date.today(), fetch_us_launches(lambda url: _download(url, timeout=10)))


def _load_cache(path: Path, url_pattern: str) -> _Schedule | None:
    try:
        with path.open("rb") as handle:
            body = handle.read(MAX_CACHE_BYTES + 1)
        if len(body) > MAX_CACHE_BYTES:
            raise ValueError("Launch cache exceeded the size limit")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("checked_on"), str):
            raise ValueError("Invalid launch cache metadata")
        rows = data.get("launches")
        if not isinstance(rows, list) or (not rows and url_pattern != _CATALOG_URL):
            raise ValueError("Invalid launch cache entries")
        launches = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid launch cache row")
            launch = _launch_event(row.get("name"), row.get("date"), row.get("url"), url_pattern)
            expires_at = row.get("expires_at")
            if expires_at is not None:
                if url_pattern != _CATALOG_URL or not isinstance(expires_at, str):
                    raise ValueError("Invalid launch cache expiration")
                launch.expires_at = datetime.fromisoformat(expires_at)
                if launch.expires_at.utcoffset() != timedelta(0):
                    raise ValueError("Launch cache expiration must be in UTC")
            provider = row.get("provider")
            if url_pattern == _CATALOG_URL:
                # Older caches lack providers; refetch so company filters work.
                if not is_provider_name(provider):
                    raise ValueError("Invalid launch cache provider")
                launch.provider = provider
            elif provider is not None:
                raise ValueError("Unexpected launch cache provider")
            launches.append(launch)
        return _Schedule(date.fromisoformat(data["checked_on"]), launches)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        _LOG.warning("Could not read cached %s: %s", path.stem, exc)
        return None


def _save_cache(path: Path, schedule: _Schedule) -> None:
    data = {
        "checked_on": schedule.checked_on.isoformat(),
        "launches": [
            {
                "name": event.name, "date": event.date, "url": event.url,
                **({"expires_at": event.expires_at.isoformat()} if event.expires_at is not None else {}),
                **({"provider": event.provider} if event.provider else {}),
            }
            for event in schedule.launches
        ],
    }
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temp_path, path)
    except OSError as exc:
        _LOG.warning("Could not save %s: %s", path.stem, exc)
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                _LOG.warning("Could not remove the temporary %s file: %s", path.stem, cleanup_error)


class _CachedSource:
    def __init__(
        self, path: Path, fetch: Callable[[], _Schedule], url_pattern: str, *,
        interval: int = REFRESH_SECONDS, retry: int = RETRY_SECONDS,
    ) -> None:
        self._path = path
        self._fetch = fetch
        self._interval = interval
        self._retry = retry
        self.schedule = _load_cache(path, url_pattern)
        self._next_refresh = 0.0
        if url_pattern == _CATALOG_URL and self.schedule is not None:
            try:
                age = max(0, time() - path.stat().st_mtime)
            except OSError as exc:
                _LOG.warning("Could not check the age of %s: %s", path.stem, exc)
            else:
                self._next_refresh = monotonic() + max(0, interval - age)

    def refresh(self) -> None:
        if monotonic() < self._next_refresh:
            return
        try:
            self.schedule = self._fetch()
        except (OSError, HTTPException, ValueError, RecursionError) as exc:
            _LOG.warning("Could not refresh %s: %s", self._path.stem, exc)
            self._next_refresh = monotonic() + self._retry
        else:
            self._next_refresh = monotonic() + self._interval
            _save_cache(self._path, self.schedule)


def _mission_key(name: str) -> str:
    payload = name.split(" | ", 1)[-1].casefold()
    key = " ".join(re.findall(r"[^\W_]+", payload))
    return _MISSION_ALIASES.get(key, key)


def _merge_launches(primary: list[LaunchEvent], supplement: list[LaunchEvent]) -> list[LaunchEvent]:
    primary_keys = [_mission_key(event.name) for event in primary]
    supplement_keys = [_mission_key(event.name) for event in supplement]
    primary_counts, supplement_counts = Counter(primary_keys), Counter(supplement_keys)
    matches = {
        key: event
        for key, event in zip(supplement_keys, supplement)
        if key and primary_counts[key] == supplement_counts[key] == 1
    }
    merged = []
    for key, event in zip(primary_keys, primary):
        if event.date == _DATE_PENDING and (alternate := matches.get(key)) is not None:
            event = replace(event, date=alternate.date, expires_at=alternate.expires_at, last_day=alternate.last_day)
        merged.append(event)
    merged.extend(event for key, event in zip(supplement_keys, supplement) if key not in matches)
    return merged


class WallpaperSchedule:
    """Keep each source's last successful schedule independently."""

    def __init__(self) -> None:
        config = Path(_config_path())
        self._calendar = _CachedSource(config.with_name("nasa_launch_schedule.json"), _fetch_schedule, _CALENDAR_URL)
        self._manifest = _CachedSource(config.with_name("nasa_launch_manifest.json"), _fetch_manifest, _MISSION_URL)
        self._catalog = _CachedSource(
            _catalog_cache_path(), _fetch_catalog, _CATALOG_URL,
            interval=CATALOG_REFRESH_SECONDS, retry=REFRESH_SECONDS,
        )

    def overlay_lines(self) -> list[str]:
        for source in (self._calendar, self._manifest, self._catalog):
            source.refresh()

        calendar, manifest, catalog = self._calendar.schedule, self._manifest.schedule, self._catalog.schedule
        if calendar is None:
            _, launches = get_nasa_data()
            checked = SCHEDULE_CHECKED
        else:
            launches, checked = calendar.launches, calendar.checked_on.isoformat()
        if manifest is None:
            manifest_launches = [LaunchEvent(name, _DATE_PENDING, url=url) for name, url in _MANIFEST_SNAPSHOT]
            manifest_checked = SCHEDULE_CHECKED
        else:
            manifest_launches, manifest_checked = manifest.launches, manifest.checked_on.isoformat()
        launches = _merge_launches(launches, manifest_launches)
        sources = [f"NASA Launch Services Program as of {manifest_checked}"]
        if catalog is not None:
            launches = _merge_launches(launches, catalog.launches)
            sources.append(f"U.S. providers: The Space Devs / Launch Library 2 ({catalog.checked_on.isoformat()})")
        return get_wallpaper_overlay_lines(
            launches, checked=checked, sources=sources, hidden_companies=hidden_launch_companies(load_config(_config_path())),
        )


def _catalog_cache_path() -> Path:
    return Path(_config_path()).with_name("us_launch_catalog.json")


def hidden_launch_companies(config: dict) -> set[str]:
    hidden = config.get("hidden_launch_companies", [])
    return {name for name in hidden if isinstance(name, str)} if isinstance(hidden, list) else set()


def catalog_companies() -> list[str]:
    """Return companies with upcoming launches in the last downloaded catalog."""
    catalog = _load_cache(_catalog_cache_path(), _CATALOG_URL)
    if catalog is None:
        return []
    return sorted({launch_company(event) for event in catalog.launches}, key=str.casefold)


def download_catalog_companies() -> list[str]:
    """Download the U.S. launch catalog now, save it for the rotator, and return its companies."""
    schedule = _fetch_catalog()
    _save_cache(_catalog_cache_path(), schedule)
    return sorted({launch_company(event) for event in schedule.launches}, key=str.casefold)
