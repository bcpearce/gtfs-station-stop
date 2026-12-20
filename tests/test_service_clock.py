"""Static arrivals are instants relative to the agency's service-day noon."""

from datetime import datetime, timedelta
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest

from gtfs_station_stop.schedule import async_build_schedule


async def _feed(tmp_path, day, times, zone="Europe/Helsinki"):
    path = tmp_path / "schedule.zip"
    with ZipFile(path, "w") as feed:
        feed.writestr(
            "agency.txt",
            f"agency_name,agency_url,agency_timezone\nA,https://example.org,{zone}\n",
        )
        feed.writestr(
            "calendar_dates.txt", f"service_id,date,exception_type\nS,{day},1\n"
        )
        feed.writestr(
            "trips.txt",
            "trip_id,route_id,service_id\n" + "".join(f"{t},R,S\n" for t in times),
        )
        feed.writestr(
            "stop_times.txt",
            "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
            + "".join(f"{t},stop,1,{t},{t}\n" for t in times),
        )
    schedule = await async_build_schedule(path)
    await schedule.async_load_stop_times({"stop"})
    return schedule


async def test_repeated_hour_has_two_distinct_arrivals(tmp_path):
    schedule = await _feed(tmp_path, "20261024", ["27:33:00", "28:33:00"])
    first = datetime.fromisoformat("2026-10-25T00:33:00Z")
    second = datetime.fromisoformat("2026-10-25T01:33:00Z")
    # Naive bounds are local to the process, including fold when applicable.
    for instant, trip in [(first, "27:33:00"), (second, "28:33:00")]:
        at = datetime.fromtimestamp(instant.timestamp())
        arrivals = schedule.get_arrivals_between_times("stop", at, at)
        assert [(a.trip, a.time) for a in arrivals] == [(trip, instant.timestamp())]

    zone = ZoneInfo("Europe/Helsinki")
    start, end = first.astimezone(zone), second.astimezone(zone)
    assert start.hour == end.hour == 3 and start.fold != end.fold
    arrivals = schedule.get_arrivals_between_times("stop", start, end)
    assert sorted(a.time for a in arrivals) == [first.timestamp(), second.timestamp()]
    tick = timedelta(microseconds=1)
    assert not schedule.get_arrivals_between_times("stop", first + tick, second - tick)


@pytest.mark.parametrize(
    ("day", "gtfs_time", "zone", "expected"),
    [
        ("20260329", "00:30:00", "Europe/Helsinki", "2026-03-28T21:30:00Z"),
        ("20261025", "03:33:00", "Europe/Helsinki", "2026-10-25T01:33:00Z"),
        ("20260328", "27:35:00", "Europe/Helsinki", "2026-03-29T01:35:00Z"),
        ("20260329", "04:35:00", "Europe/Helsinki", "2026-03-29T01:35:00Z"),
        ("20260307", "47:30:00", "America/New_York", "2026-03-09T04:30:00Z"),
    ],
)
async def test_service_day_window(tmp_path, day, gtfs_time, zone, expected):
    schedule = await _feed(tmp_path, day, [gtfs_time], zone)
    instant = datetime.fromisoformat(expected)
    at = datetime.fromtimestamp(instant.timestamp())
    arrivals = schedule.get_arrivals_between_times("stop", at, at)
    assert [a.time for a in arrivals] == [instant.timestamp()]
