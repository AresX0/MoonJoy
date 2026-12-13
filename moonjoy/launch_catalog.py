"""Read upcoming launches operated by U.S. providers from Launch Library 2."""

import json
from calendar import monthrange
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from moonjoy.nasa_data import LaunchEvent

_BASE_URL = "https://ll.thespacedevs.com/2.3.0/"
_PAGE_SIZE = 100
_UPCOMING_STATUSES = {1, 2, 5, 8}  # Go, TBD, Hold, TBC
_MONTHS = "January February March April May June July August September October November December".split()


def _rows(
    download: Callable[[str], bytes],
    endpoint: str,
    max_pages: int,
    mode: str = "list",
    **filters: str,
) -> Iterator[dict]:
    seen: set[int | str] = set()
    for offset in range(0, max_pages * _PAGE_SIZE, _PAGE_SIZE):
        # Rebuild each URL from known filters; never follow a provider-supplied URL.
        query = urlencode(dict(filters, limit=_PAGE_SIZE, offset=offset, mode=mode))
        page = json.loads(download(f"{_BASE_URL}{endpoint}?{query}"))
        if not isinstance(page, dict) or not isinstance(rows := page.get("results"), list):
            raise ValueError("Invalid Launch Library page")
        next_page = page.get("next")
        count = page.get("count")
        if (
            type(count) is not int
            or len(rows) != min(_PAGE_SIZE, count - offset)
            or "next" not in page
            or (next_page is not None and not isinstance(next_page, str))
            or bool(next_page) != (count > offset + len(rows))
        ):
            raise ValueError("Incomplete Launch Library page")
        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(row_id := row.get("id"), (int, str))
                or isinstance(row_id, bool)
                or row_id in seen
            ):
                raise ValueError("Invalid or repeated Launch Library ID")
            seen.add(row_id)
            yield row
        if not next_page:
            return
    raise ValueError("Launch Library pagination exceeded its request limit")


def is_provider_name(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 120 and value.isprintable() and value == value.strip()


def _utc_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("Invalid UTC timestamp from Launch Library")
    return datetime.fromisoformat(value)


def _timing(row: dict) -> tuple[str, datetime | None]:
    precision = row.get("net_precision")
    if precision is None:
        return "Date pending", None
    if not isinstance(precision, dict) or type(kind := precision.get("id")) is not int:
        raise ValueError("Invalid Launch Library date precision")
    net = _utc_datetime(row.get("net"))
    year, month = net.year, net.month
    day_start = net.replace(hour=0, minute=0, second=0, microsecond=0)
    day_label = f"{_MONTHS[month - 1]} {net.day}, {year}"

    if kind in (0, 1, 2):
        if kind == 0:
            clock, interval = net.strftime("%H:%M:%S"), timedelta(seconds=1)
        elif kind == 1:
            clock, interval = net.strftime("%H:%M"), timedelta(minutes=1)
        else:
            clock, interval = f"around {net:%H}:00", timedelta(hours=1)
        window_end = row.get("window_end")
        end = net if window_end is None else _utc_datetime(window_end)
        expires = end if end > net else net + interval
        return f"NET {day_label} {clock} UTC", expires
    if kind in (3, 4, 5):
        return f"NET {day_label}", day_start + timedelta(days=1)
    if kind == 6:
        monday = day_start - timedelta(days=net.weekday())
        return f"Week of {_MONTHS[monday.month - 1]} {monday.day}, {monday.year}", monday + timedelta(days=7)
    if kind == 7:
        label = f"{_MONTHS[month - 1]} {year}"
    elif 8 <= kind <= 11:
        label, month = f"Q{kind - 7} {year}", (kind - 7) * 3
    elif kind in (12, 13):
        label, month = f"{'First' if kind == 12 else 'Second'} half of {year}", (kind - 11) * 6
    elif kind == 14:
        label, month = str(year), 12
    elif kind == 15:
        # The catalog uses the launch country's fiscal calendar.
        return f"Fiscal year estimate ({year})", None
    elif kind == 16:
        decade = year - year % 10
        label, year, month = f"{decade}s", decade + 9, 12
    else:
        raise ValueError("Unknown Launch Library date precision")
    last_day = datetime(year, month, monthrange(year, month)[1], tzinfo=UTC)
    return label, last_day + timedelta(days=1)


def fetch_us_launches(download: Callable[[str], bytes]) -> list[LaunchEvent]:
    provider_ids = []
    for agency in _rows(download, "agencies/", 3, country_code="USA", ordering="id"):
        provider_id = agency["id"]
        if type(provider_id) is not int or provider_id <= 0:
            raise ValueError("Invalid Launch Library provider ID")
        provider_ids.append(str(provider_id))
    if not provider_ids:
        raise ValueError("Launch Library returned no U.S. providers")

    launches = []
    # Normal mode is needed for each launch's provider name.
    for row in _rows(
        download, "launches/upcoming/", 10, "normal", lsp__id=",".join(provider_ids),
        hide_recent_previous="true", ordering="net,id",
    ):
        status = row.get("status")
        if not isinstance(status, dict) or type(status_id := status.get("id")) is not int or not 1 <= status_id <= 9:
            raise ValueError("Invalid Launch Library launch status")
        if status_id not in _UPCOMING_STATUSES:
            continue
        name, launch_id = row.get("name"), row["id"]
        if (
            not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 240
            or not isinstance(launch_id, str) or str(UUID(launch_id)) != launch_id
        ):
            raise ValueError("Invalid Launch Library launch entry")
        provider = row.get("launch_service_provider")
        if not isinstance(provider, dict) or not is_provider_name(provider_name := provider.get("name")):
            raise ValueError("Invalid Launch Library launch provider")
        label, expires_at = _timing(row)
        launches.append(LaunchEvent(
            name, label, url=f"{_BASE_URL}launches/{launch_id}/", expires_at=expires_at, provider=provider_name,
        ))
    return launches
