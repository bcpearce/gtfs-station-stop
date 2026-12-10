"""Tests for the composite feed subject."""

import time

import pytest
from google.transit import gtfs_realtime_pb2

from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.multi_feed_subject import MultiFeedSubject
from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.stop_times import StopTimesDataset


def make_feed(*trips: tuple[str, str, float]) -> gtfs_realtime_pb2.FeedMessage:
    """Build a feed of (route_id, stop_id, arrival_time) trip updates."""
    feed = gtfs_realtime_pb2.FeedMessage()
    for i, (route_id, stop_id, arrival_time) in enumerate(trips):
        entity = feed.entity.add()
        entity.id = f"trip_update:{i}"
        entity.trip_update.trip.trip_id = f"TRIP_{route_id}_{i}"
        entity.trip_update.trip.route_id = route_id
        stop_time_update = entity.trip_update.stop_time_update.add()
        stop_time_update.stop_id = stop_id
        stop_time_update.arrival.time = int(arrival_time)
    return feed


class FakeFeedSubject(FeedSubject):
    """A feed subject with a canned feed, or an error to raise instead."""

    def __init__(self, feed=None, error: Exception | None = None, **kwargs) -> None:
        super().__init__([], **kwargs)
        self.feed = feed if feed is not None else gtfs_realtime_pb2.FeedMessage()
        self.error = error
        self.fetch_count = 0

    def _get_gtfs_feed(self) -> gtfs_realtime_pb2.FeedMessage:
        self.fetch_count += 1
        if self.error is not None:
            raise self.error
        return self.feed

    async def _async_get_gtfs_feed(self, session) -> gtfs_realtime_pb2.FeedMessage:
        return self._get_gtfs_feed()


@pytest.fixture
def now() -> float:
    return time.time()


def test_children_share_the_subscribers():
    children = [FakeFeedSubject(), FakeFeedSubject()]
    subject = MultiFeedSubject(children)
    stop = StationStop("11011", subject)

    assert subject.children == tuple(children)
    assert all(child.subscribers is subject.subscribers for child in children)
    assert all(stop in child.subscribers["11011"] for child in children)


def test_a_composite_has_no_feed_of_its_own():
    subject = MultiFeedSubject([FakeFeedSubject()])

    with pytest.raises(NotImplementedError):
        subject._get_gtfs_feed()


def test_arrivals_from_every_child_survive_one_update(now):
    """
    Resetting the subscribers once keeps a child from erasing the arrivals of
    another.
    """
    realtime = FakeFeedSubject(make_feed(("A", "11011", now + 300)))
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([realtime, umo])
    stop = StationStop("11011", subject)

    subject.update()

    assert {arrival.route for arrival in stop.arrivals} == {"A", "193"}
    assert subject.last_errors == {}
    assert stop.last_updated is not None


async def test_arrivals_from_every_child_survive_one_async_update(now):
    realtime = FakeFeedSubject(make_feed(("A", "11011", now + 300)))
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([realtime, umo])
    stop = StationStop("11011", subject)

    await subject.async_update(session=None)

    assert {arrival.route for arrival in stop.arrivals} == {"A", "193"}


def test_a_failed_child_does_not_blank_the_others(now):
    error = ConnectionError("feed is down")
    realtime = FakeFeedSubject(error=error)
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([realtime, umo])
    stop = StationStop("11011", subject)

    subject.update()

    assert [arrival.route for arrival in stop.arrivals] == ["193"]
    assert subject.last_errors == {realtime: error}


async def test_a_failed_child_does_not_cancel_the_others(now):
    """A task group would cancel the sibling fetches of a failed child."""
    realtime = FakeFeedSubject(error=ConnectionError("feed is down"))
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([realtime, umo])
    stop = StationStop("11011", subject)

    await subject.async_update(session=None)

    assert [arrival.route for arrival in stop.arrivals] == ["193"]
    assert umo.fetch_count == 1


def test_one_failed_child_raises_its_own_error():
    error = ConnectionError("feed is down")
    subject = MultiFeedSubject([FakeFeedSubject(error=error)])
    stop = StationStop("11011", subject)

    with pytest.raises(ConnectionError, match="feed is down"):
        subject.update()
    # the arrivals of the previous pass are kept, as nothing could be updated
    assert stop.last_updated is None


def test_every_child_failing_raises_a_group():
    subject = MultiFeedSubject(
        [
            FakeFeedSubject(error=ConnectionError("first is down")),
            FakeFeedSubject(error=ConnectionError("second is down")),
        ]
    )

    with pytest.raises(ExceptionGroup) as exc_info:
        subject.update()
    assert len(exc_info.value.exceptions) == 2


def test_an_owned_route_is_dropped_from_the_other_children(now):
    """
    Two feeds reporting one route cannot be deduplicated, so the route is taken
    from the child that owns it.
    """
    realtime = FakeFeedSubject(
        make_feed(("A", "11011", now + 300), ("193", "11011", now + 60))
    )
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([(realtime, None), (umo, {"193", "194", "195"})])
    stop = StationStop("11011", subject)

    subject.update()

    routes = sorted(arrival.route for arrival in stop.arrivals)
    assert routes == ["193", "A"]
    # the arrival for the owned route came from the child that owns it
    owned = next(arrival for arrival in stop.arrivals if arrival.route == "193")
    assert owned.time == int(now + 600)


def test_an_unowned_route_is_not_dropped(now):
    realtime = FakeFeedSubject(make_feed(("A", "11011", now + 300)))
    umo = FakeFeedSubject(make_feed(("193", "11011", now + 600)))
    subject = MultiFeedSubject([(realtime, {"A"}), (umo, {"193"})])
    stop = StationStop("11011", subject)

    subject.update()

    assert sorted(arrival.route for arrival in stop.arrivals) == ["193", "A"]


def test_stop_times_ds_propagates_to_the_children():
    children = [FakeFeedSubject(), FakeFeedSubject()]
    subject = MultiFeedSubject(children)
    stop_times_ds = StopTimesDataset()

    assert all(child.stop_times_ds is None for child in children)

    subject.stop_times_ds = stop_times_ds

    assert subject.stop_times_ds is stop_times_ds
    assert all(child.stop_times_ds is stop_times_ds for child in children)


def test_stop_times_ds_from_the_constructor_propagates():
    children = [FakeFeedSubject()]
    stop_times_ds = StopTimesDataset()

    subject = MultiFeedSubject(children, stop_times_ds=stop_times_ds)

    assert subject.stop_times_ds is stop_times_ds
    assert all(child.stop_times_ds is stop_times_ds for child in children)


def test_max_api_calls_per_second_propagates_to_the_children():
    children = [FakeFeedSubject(), FakeFeedSubject()]
    subject = MultiFeedSubject(children)

    subject.max_api_calls_per_second = 1

    assert all(child.max_api_calls_per_second == 1 for child in children)

    subject.delay_between_api_calls = 2

    assert all(child.max_api_calls_per_second == 0.5 for child in children)


def test_max_api_calls_per_second_is_still_validated():
    subject = MultiFeedSubject([FakeFeedSubject()])

    with pytest.raises(ValueError, match="cannot be negative"):
        subject.max_api_calls_per_second = -1


def test_headers_are_not_propagated():
    """Each feed keeps its own headers, as only some need an API key."""
    with_key = FakeFeedSubject(headers={"apikey": "SECRET"})
    without_key = FakeFeedSubject()
    subject = MultiFeedSubject([with_key, without_key])

    subject.headers = {"other": "value"}

    assert with_key.headers == {"apikey": "SECRET"}
    assert without_key.headers is None
    assert subject.headers == {"other": "value"}
