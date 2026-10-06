"""
Live tests against the Umo IQ public feed.

The feed needs no API key, but these tests reach the network, so they are opt in:

    UMO_LIVE=1 uv run pytest tests/test_umo_live.py

Portland Streetcar publishes realtime predictions only through this feed. Its stops
are in TriMet's static GTFS but never in TriMet's GTFS Realtime feed.
see https://github.com/bcpearce/homeassistant-gtfs-realtime/issues/137
"""

import os
import time

import pytest

from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.umo_feed import UmoFeedSubject

UMO_AGENCY = "portland-sc"
# SW Park & Market, served by the NS and B lines
UMO_STOP_IDS = ["11011", "10766"]

pytestmark = pytest.mark.skipif(
    not os.environ.get("UMO_LIVE"),
    reason="set UMO_LIVE=1 to run the live Umo IQ feed tests",
)


@pytest.fixture
def umo_feed_subject() -> UmoFeedSubject:
    return UmoFeedSubject(UMO_AGENCY, max_api_calls_per_second=2)


async def test_live_predictions_produce_arrivals(umo_feed_subject):
    """The live feed yields arrivals for stops absent from TriMet's realtime feed."""
    stops = [StationStop(stop_id, umo_feed_subject) for stop_id in UMO_STOP_IDS]

    await umo_feed_subject.async_update()

    arrivals = [arrival for stop in stops for arrival in stop.arrivals]
    assert len(arrivals) > 0
    # the GTFS route ids of the Portland Streetcar lines
    assert {arrival.route for arrival in arrivals} <= {"193", "194", "195"}
    # the feed reports absolute times, within a few hours of now
    now = time.time()
    assert all(arrival.time is not None for arrival in arrivals)
    assert all(now - 300 < arrival.time < now + 4 * 60 * 60 for arrival in arrivals)


async def test_live_arrival_times_are_relative(umo_feed_subject):
    """An absolute time needs no stop times dataset to become a relative one."""
    stop = StationStop(UMO_STOP_IDS[0], umo_feed_subject)

    await umo_feed_subject.async_update()
    time_to_arrivals = stop.get_time_to_arrivals()

    assert len(time_to_arrivals) > 0
    assert all(-300 < arrival.time < 4 * 60 * 60 for arrival in time_to_arrivals)


async def test_live_vehicles_are_attached(umo_feed_subject):
    """A prediction names its vehicle, which the vehicle locations feed places."""
    stops = [StationStop(stop_id, umo_feed_subject) for stop_id in UMO_STOP_IDS]

    await umo_feed_subject.async_update()

    vehicles = [
        arrival.vehicle
        for stop in stops
        for arrival in stop.arrivals
        if arrival.vehicle is not None
    ]
    assert len(vehicles) > 0
    # Portland, Oregon
    assert all(44 < vehicle.latitude < 46 for vehicle in vehicles)
    assert all(-124 < vehicle.longitude < -122 for vehicle in vehicles)


async def test_live_arrivals_name_their_destination(umo_feed_subject):
    """The feed names a destination, which is preferred over a stop id for display."""
    stops = [StationStop(stop_id, umo_feed_subject) for stop_id in UMO_STOP_IDS]

    await umo_feed_subject.async_update()

    arrivals = [arrival for stop in stops for arrival in stop.arrivals]
    assert len(arrivals) > 0
    assert all(arrival.destination_name for arrival in arrivals)
    # the feed titles a direction by its line and its terminus
    assert all(" to " in arrival.destination_name for arrival in arrivals)
