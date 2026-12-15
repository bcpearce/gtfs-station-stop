"""Test Schedule."""

import hashlib
from dataclasses import asdict
from datetime import date, datetime

import pytest
import syrupy.filters
from aiohttp import ClientSession

from gtfs_station_stop.calendar import Service, ServiceDays
from gtfs_station_stop.route_info import RouteInfoDataset
from gtfs_station_stop.schedule import (
    GtfsSchedule,
    async_build_schedule,
)
from gtfs_station_stop.stop_times import StopTime, StopTimesDataset
from gtfs_station_stop.trip_info import TripInfo

schedule_filter = syrupy.filters.props("download_dir_path", "resources")


@pytest.fixture(params=["from_url", "from_local_file"])
async def gtfs_mock_schedule(request, mock_feed_server, test_directory) -> GtfsSchedule:
    schedule: GtfsSchedule | None = None
    if request.param == "from_url":
        async with ClientSession() as session:
            schedule = await async_build_schedule(
                *[
                    url
                    for url in mock_feed_server.static_urls
                    if url.endswith("gtfs_static.zip")
                ],
                session=session,
            )
    elif request.param == "from_local_file":
        schedule = await async_build_schedule(
            *[test_directory / "data" / "gtfs_static.zip"]
        )
    return schedule


async def test_async_build_schedule(gtfs_mock_schedule, snapshot):
    assert snapshot(exclude=schedule_filter) == asdict(gtfs_mock_schedule)
    assert isinstance(gtfs_mock_schedule.stop_times_ds, StopTimesDataset)

    assert gtfs_mock_schedule.get_route_color("X") == "EE352E"
    assert gtfs_mock_schedule.get_route_text_color("Y") == "FFFFFF"
    assert gtfs_mock_schedule.get_trip_headsign("123_X..N01R") == "Northbound X"
    assert gtfs_mock_schedule.get_route_type("X") == "Subway"
    assert gtfs_mock_schedule.get_stop_info("101S").parent.id == "101"
    assert gtfs_mock_schedule.get_stop_info("101S").name == "Test Station Main St"


async def test_async_build_schedule_download_uses_stable_hash(
    mock_feed_server, tmp_path
):
    url = next(
        url for url in mock_feed_server.static_urls if url.endswith("gtfs_static.zip")
    )
    schedule = GtfsSchedule(download_dir_path=tmp_path)

    await schedule.async_build_schedule(url)

    expected_path = tmp_path / (
        f"{hashlib.sha256(str(url).encode('utf-8')).hexdigest()[:16]}.zip"
    )
    assert expected_path.is_file()
    assert expected_path in schedule.resources


async def test_async_build_schedule_add_data_later(mock_feed_server, snapshot):
    schedule: GtfsSchedule = await async_build_schedule(
        *[
            url
            for url in mock_feed_server.static_urls
            if url.endswith("gtfs_static.zip")
        ]
    )
    orig_data = asdict(schedule)

    await schedule.async_build_schedule(
        *[
            url
            for url in mock_feed_server.static_urls
            if url.endswith("gtfs_static_supl.zip")
        ]
    )
    await schedule.async_load_stop_times()

    assert orig_data != asdict(schedule)
    assert snapshot(exclude=schedule_filter) == asdict(schedule)
    assert isinstance(schedule.stop_times_ds, StopTimesDataset)
    assert isinstance(schedule.route_info_ds, RouteInfoDataset)


async def test_async_build_schedule_nested(mock_feed_server, snapshot):
    schedule: GtfsSchedule = await async_build_schedule(
        *[
            url
            for url in mock_feed_server.static_urls
            if url.endswith("gtfs_nested.zip")
        ]
    )
    assert snapshot(exclude=schedule_filter) == asdict(schedule)


async def test_stop_time_filtering(gtfs_mock_schedule, snapshot):
    await gtfs_mock_schedule.async_load_stop_times({"101N"})

    assert snapshot(
        exclude=syrupy.filters.props("download_dir_path", "resources")
    ) == asdict(gtfs_mock_schedule)

    assert gtfs_mock_schedule.stop_times_ds.get("STOP_TIME_TRIP", 1) is not None


async def test_scheduled_arrival(gtfs_mock_schedule):
    await gtfs_mock_schedule.async_load_stop_times(
        set(gtfs_mock_schedule.station_stop_info_ds.station_stop_infos.keys())
    )

    arrivals = gtfs_mock_schedule.get_arrivals_between_times(
        "102S",
        datetime(year=2024, month=1, day=1, hour=0),
        datetime(year=2024, month=1, day=1, hour=1),
    )
    assert len(arrivals) == 3

    arrivals = gtfs_mock_schedule.get_arrivals_between_times(
        "102S",
        datetime(year=2024, month=1, day=1, hour=0, minute=0),
        datetime(year=2024, month=1, day=1, hour=0, minute=25),
    )
    assert len(arrivals) == 2


def test_scheduled_arrival_after_midnight_uses_previous_service_day():
    schedule = GtfsSchedule()
    schedule.calendar.services["service"] = Service(
        "service",
        ServiceDays(True, False, False, False, False, False, False),
        date(2024, 1, 1),
        date(2024, 1, 1),
    )
    schedule.trip_info_ds.trip_infos["trip"] = TripInfo(
        {
            "trip_id": "trip",
            "route_id": "route",
            "service_id": "service",
        }
    )
    schedule.stop_times_ds.stop_times["trip"] = {
        1: StopTime(
            {
                "trip_id": "trip",
                "stop_id": "stop",
                "stop_sequence": "1",
                "arrival_time": "25:30:00",
            }
        )
    }

    arrivals = schedule.get_arrivals_between_times(
        "stop",
        datetime(2024, 1, 2, 1, 15),
        datetime(2024, 1, 2, 2, 0),
    )

    assert len(arrivals) == 1
    assert arrivals[0].trip == "trip"
    assert arrivals[0].time == datetime(2024, 1, 2, 1, 30).timestamp()
    assert arrivals[0].stop_sequence == 1
