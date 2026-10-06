"""Test Stop Times"""

import datetime
import pathlib
import time

from freezegun import freeze_time

from gtfs_station_stop.arrival import Arrival
from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.stop_times import GtfsArrivalDepartureTime

TEST_DIRECTORY = pathlib.Path(__file__).parent.resolve()


def test_gtfs_arrival_departure_time():
    time1 = GtfsArrivalDepartureTime.strptime("24:00:00")
    assert (time1.hour, time1.minute, time1.second) == (24, 0, 0)
    time1 = GtfsArrivalDepartureTime.strptime("11:59:11")
    assert (time1.hour, time1.minute, time1.second) == (11, 59, 11)
    time1 = GtfsArrivalDepartureTime.strptime("08:00:01")
    assert (time1.hour, time1.minute, time1.second) == (8, 0, 1)


def test_stop_times_from_zip(stop_times_dataset):
    assert stop_times_dataset.get("STOP_TIME_TRIP", 1).stop_id == "101N"
    assert stop_times_dataset.get("STOP_TIME_TRIP", 2).stop_id == "102N"
    assert stop_times_dataset.get("STOP_TIME_TRIP", 3).stop_id == "103N"
    assert stop_times_dataset.get("654_Y..S05R", 1) is None


@freeze_time(datetime.datetime.fromtimestamp(5 * 60 * 60, tz=datetime.UTC))
def test_stop_times_merged_with_realtime_arrival(feed_subject, stop_times_dataset):
    arrival_1 = Arrival(route="A", trip="STOP_TIME_TRIP", delay=-1200, stop_sequence=1)
    arrival_2 = Arrival(route="A", trip="STOP_TIME_TRIP", delay=300, stop_sequence=2)

    station_stop_1 = StationStop("101N", feed_subject)
    station_stop_2 = StationStop("102N", feed_subject)

    station_stop_1.arrivals.append(arrival_1)
    station_stop_2.arrivals.append(arrival_2)

    times = [
        ss.get_time_to_arrivals(time.time(), stop_times_dataset=stop_times_dataset)[
            0
        ].time
        for ss in [station_stop_1, station_stop_2]
    ]

    assert times == [8 * 60, 35 * 60]


@freeze_time(datetime.datetime.fromtimestamp(5 * 60 * 60, tz=datetime.UTC))
def test_stop_times_merged_with_realtime_departure(feed_subject, stop_times_dataset):
    """A departure only update resolves against the scheduled departure time."""
    arrival = Arrival(
        route="A", trip="DEPARTURE_ONLY_TRIP", departure_delay=120, stop_sequence=1
    )

    station_stop = StationStop("102N", feed_subject)
    station_stop.arrivals.append(arrival)

    resolved = station_stop.get_time_to_arrivals(
        time.time(), stop_times_dataset=stop_times_dataset
    )[0]

    # scheduled 05:40:00, 2 minutes late, 5 hours into the service day
    assert resolved.departure_time == 42 * 60
    assert resolved.time is None


@freeze_time(datetime.datetime.fromtimestamp(15 * 60, tz=datetime.UTC))
def test_stop_times_past_midnight(feed_subject, stop_times_dataset):
    """
    GTFS times may exceed 24 hours, a 24:30:00 stop time is 00:30:00 on the day
    after the service day started.
    """
    arrival = Arrival(route="A", trip="OWL_TRIP", delay=60, stop_sequence=1)

    station_stop = StationStop("103N", feed_subject)
    station_stop.arrivals.append(arrival)

    resolved = station_stop.get_time_to_arrivals(
        time.time(), stop_times_dataset=stop_times_dataset
    )[0]

    # scheduled 24:30:00, 1 minute late, 15 minutes past midnight
    assert resolved.time == 16 * 60


def test_stop_times_unresolvable_delay_is_none(feed_subject, stop_times_dataset):
    """An unknown trip or sequence yields no time rather than a nonsense one."""
    station_stop = StationStop("101N", feed_subject)
    station_stop.arrivals.extend(
        [
            Arrival(route="A", trip="NOT_A_TRIP", delay=60, stop_sequence=1),
            Arrival(route="A", trip="STOP_TIME_TRIP", delay=60, stop_sequence=99),
            Arrival(route="A", trip="STOP_TIME_TRIP", delay=60),
        ]
    )

    resolved = station_stop.get_time_to_arrivals(
        time.time(), stop_times_dataset=stop_times_dataset
    )

    assert [a.time for a in resolved] == [None, None, None]


def test_stop_times_delay_without_dataset_is_none(feed_subject):
    """Without static data a delay cannot be turned into a time."""
    station_stop = StationStop("101N", feed_subject)
    station_stop.arrivals.append(
        Arrival(route="A", trip="STOP_TIME_TRIP", delay=60, stop_sequence=1)
    )

    assert station_stop.get_time_to_arrivals(time.time())[0].time is None
