import math
from datetime import datetime, timedelta

import pytest
from aiohttp import ClientSession
from google.transit import gtfs_realtime_pb2

from gtfs_station_stop.arrival import Arrival, ArrivalSource
from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.stop_times import StopTimesDataset


class MockSchedule:
    def __init__(self, arrivals_by_stop):
        self.arrivals_by_stop = arrivals_by_stop
        self.queried_stops = []

    def get_arrivals_between_times(self, stop_id, start, end):
        assert end - start == timedelta(hours=24)
        self.queried_stops.append(stop_id)
        return self.arrivals_by_stop.get(stop_id, [])


def test_init_FeedSubject():
    fs = FeedSubject(set(["http://feed_1", "http://feed_2"]))
    assert len(fs.realtime_feed_uris) == 2
    fs = FeedSubject(
        ["http://feed_1", "http://feed_2", "http://feed_2", "http://feed_3"]
    )
    assert len(fs.realtime_feed_uris) == 3


@pytest.mark.parametrize("async_mode", [False, True])
async def test_feed_retrieval_includes_scheduled_arrivals(async_mode):
    now = datetime.now().timestamp()
    schedule = MockSchedule(
        {
            "101N": [
                Arrival(
                    route="R",
                    trip="trip-1",
                    time=now + 60,
                    stop_sequence=1,
                    source=ArrivalSource.SCHEDULED,
                )
            ]
        }
    )
    fs = FeedSubject([], schedule=schedule, max_scheduled_arrivals=1)
    station_stops = [StationStop("101N", fs)]

    if async_mode:
        async with ClientSession() as session:
            feed = await fs._async_get_gtfs_feed(session)
    else:
        feed = fs._get_gtfs_feed()

    assert len(feed.entity) == 0
    fs._notify_updates(feed)
    assert schedule.queried_stops == ["101N"]
    assert station_stops[0].arrivals[0].trip == "trip-1"
    assert station_stops[0].arrivals[0].source is ArrivalSource.SCHEDULED
    assert station_stops[0].arrivals[0] is schedule.arrivals_by_stop["101N"][0]
    assert len(station_stops) == 1


def test_scheduled_arrival_limits_and_realtime_deduplication():
    now = datetime.now().timestamp()
    schedule = MockSchedule(
        {
            "101N": [
                Arrival(
                    route="R",
                    trip="realtime-trip",
                    time=now + 60,
                    source=ArrivalSource.SCHEDULED,
                ),
                Arrival(
                    route="R",
                    trip="trip-1",
                    time=now + 120,
                    source=ArrivalSource.SCHEDULED,
                ),
                Arrival(
                    route="R",
                    trip="trip-2",
                    time=now + 180,
                    source=ArrivalSource.SCHEDULED,
                ),
            ],
            "102N": [
                Arrival(
                    route="R",
                    trip="trip-3",
                    time=now + 30,
                    source=ArrivalSource.SCHEDULED,
                ),
                Arrival(
                    route="R",
                    trip="trip-4",
                    time=now + 240,
                    source=ArrivalSource.SCHEDULED,
                ),
            ],
            "103N": [
                Arrival(
                    route="R",
                    trip="trip-5",
                    time=now + 10,
                    source=ArrivalSource.SCHEDULED,
                )
            ],
            "104N": [
                Arrival(
                    route="R",
                    trip="trip-6",
                    time=now + 20,
                    source=ArrivalSource.SCHEDULED,
                )
            ],
        }
    )
    fs = FeedSubject(
        [],
        schedule=schedule,
        max_scheduled_arrivals={"101N": 1, "102N": 2, "103N": 0},
    )
    station_stops = [
        StationStop("101N", fs),
        StationStop("102N", fs),
        StationStop("103N", fs),
        StationStop("104N", fs),
    ]

    feed = gtfs_realtime_pb2.FeedMessage()
    realtime_entity = feed.entity.add(id="realtime")
    realtime_entity.trip_update.trip.trip_id = "realtime-trip"
    realtime_entity.trip_update.trip.route_id = "R"
    realtime_stop_update = realtime_entity.trip_update.stop_time_update.add()
    realtime_stop_update.stop_id = "101N"
    realtime_stop_update.arrival.time = int(now + 60)
    fs._notify_updates(feed)

    scheduled_trip_ids = {
        arrival.trip
        for stop in station_stops
        for arrival in stop.arrivals
        if arrival.source is ArrivalSource.SCHEDULED
    }
    assert scheduled_trip_ids == {"trip-1", "trip-3", "trip-4"}
    realtime_arrival = next(
        arrival
        for arrival in station_stops[0].arrivals
        if arrival.trip == "realtime-trip"
    )
    assert realtime_arrival.source is ArrivalSource.REALTIME
    assert schedule.queried_stops == ["101N", "102N"]
    assert len(station_stops) == 4


def test_integer_scheduled_arrival_limit_applies_across_stops():
    now = datetime.now().timestamp()
    schedule = MockSchedule(
        {
            "101N": [
                Arrival(
                    route="R",
                    trip="trip-1",
                    time=now + 120,
                    source=ArrivalSource.SCHEDULED,
                ),
                Arrival(
                    route="R",
                    trip="trip-2",
                    time=now + 240,
                    source=ArrivalSource.SCHEDULED,
                ),
            ],
            "102N": [
                Arrival(
                    route="R",
                    trip="trip-3",
                    time=now + 60,
                    source=ArrivalSource.SCHEDULED,
                ),
                Arrival(
                    route="R",
                    trip="trip-4",
                    time=now + 180,
                    source=ArrivalSource.SCHEDULED,
                ),
            ],
        }
    )
    fs = FeedSubject([], schedule=schedule, max_scheduled_arrivals=2)
    station_stops = [StationStop("101N", fs), StationStop("102N", fs)]

    feed = fs._get_gtfs_feed()
    fs._notify_updates(feed)

    assert len(feed.entity) == 0
    assert {arrival.trip for stop in station_stops for arrival in stop.arrivals} == {
        "trip-1",
        "trip-3",
    }
    assert len(station_stops) == 2


@pytest.mark.parametrize(
    ("limit", "error"),
    [
        (-1, ValueError),
        (True, TypeError),
        (1.5, TypeError),
        ({"101N": -1}, ValueError),
        ({"101N": True}, TypeError),
        ({"101N": "2"}, TypeError),
        ({101: 2}, TypeError),
    ],
)
def test_scheduled_arrival_limit_validation(limit, error):
    with pytest.raises(error):
        FeedSubject([], max_scheduled_arrivals=limit)
    with pytest.raises(error):
        FeedSubject([]).max_scheduled_arrivals = limit


def test_zero_limit_or_missing_schedule_skips_scheduled_arrivals():
    now = datetime.now().timestamp()
    schedule = MockSchedule(
        {"101N": [Arrival(route="R", trip="trip-1", time=now + 60)]}
    )
    disabled_subject = FeedSubject([], schedule=schedule, max_scheduled_arrivals=0)
    station_stop = StationStop("101N", disabled_subject)
    assert len(disabled_subject._get_gtfs_feed().entity) == 0
    assert schedule.queried_stops == []

    no_schedule_subject = FeedSubject([], max_scheduled_arrivals=1)
    station_stop_without_schedule = StationStop("101N", no_schedule_subject)
    assert len(no_schedule_subject._get_gtfs_feed().entity) == 0
    assert station_stop.id == station_stop_without_schedule.id


def test_FeedSubject_update_does_not_throw_with_zero_uris():
    fs = FeedSubject([])
    fs.update()


def test_rate_limiting():
    fs = FeedSubject([])
    fs.delay_between_api_calls = 0.5
    assert fs.max_api_calls_per_second is not None
    assert math.isclose(fs.max_api_calls_per_second, 2, abs_tol=0.0001)

    fs.max_api_calls_per_second = 3
    assert fs.max_api_calls_per_second is not None
    assert math.isclose(fs.delay_between_api_calls, 0.33333, abs_tol=0.0001)

    fs.max_api_calls_per_second = None
    assert fs.delay_between_api_calls is None


def test_stop_times_ds_defaults_to_none():
    assert FeedSubject([]).stop_times_ds is None


def test_stop_times_ds_can_be_injected_or_assigned(stop_times_dataset):
    fs = FeedSubject([], stop_times_ds=stop_times_dataset)
    assert fs.stop_times_ds is stop_times_dataset

    fs = FeedSubject([])
    fs.stop_times_ds = stop_times_dataset
    assert fs.stop_times_ds is stop_times_dataset

    fs.stop_times_ds = None
    assert fs.stop_times_ds is None


def test_resolve_stop_id_without_stop_times(mock_feed_subject):
    """A stop known only by sequence cannot be resolved without static data."""
    stu = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate()
    stu.stop_sequence = 1
    assert mock_feed_subject._resolve_stop_id("STOP_TIME_TRIP", stu) is None

    stu.stop_id = "101N"
    assert mock_feed_subject._resolve_stop_id("STOP_TIME_TRIP", stu) == "101N"


def test_resolve_stop_id_from_stop_sequence(mock_feed_subject, stop_times_dataset):
    """A stop known only by sequence resolves through stop_times.txt."""
    mock_feed_subject.stop_times_ds = stop_times_dataset

    stu = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate()
    stu.stop_sequence = 2
    assert mock_feed_subject._resolve_stop_id("STOP_TIME_TRIP", stu) == "102N"

    # an explicit stop_id always wins over the sequence lookup
    stu.stop_id = "104N"
    assert mock_feed_subject._resolve_stop_id("STOP_TIME_TRIP", stu) == "104N"

    stu = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate()
    stu.stop_sequence = 9
    assert mock_feed_subject._resolve_stop_id("STOP_TIME_TRIP", stu) is None

    assert isinstance(mock_feed_subject.stop_times_ds, StopTimesDataset)
