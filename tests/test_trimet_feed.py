"""
Live tests against the TriMet feeds.

TriMet identifies a stop in its realtime feed by `stop_sequence` only, which these
tests cover end to end against the real feeds. They are skipped unless an app ID is
provided in the environment, and they download a large static dataset, so they are
not part of a normal run. A test is also skipped when the feed reports no service for
a test stop at the time it runs:

    TRIMET_APP_ID=<your app id> uv run pytest tests/test_trimet_feed.py

Never commit an app ID, pass it in the environment or a local `.env` file.
see https://developer.trimet.org/GTFS.shtml
"""

import os

import pytest

from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.schedule import GtfsSchedule
from gtfs_station_stop.station_stop import StationStop

TRIMET_APP_ID = os.environ.get("TRIMET_APP_ID")
TRIMET_STATIC_URL = "https://developer.trimet.org/schedule/gtfs.zip"
TRIMET_TRIP_UPDATE_URL = "https://developer.trimet.org/ws/V1/TripUpdate/"
# A bus stop and a MAX stop, as reported in
# https://github.com/bcpearce/homeassistant-gtfs-realtime/issues/137
TRIMET_STOP_IDS = ["1496", "11011"]

pytestmark = pytest.mark.skipif(
    not TRIMET_APP_ID,
    reason="set TRIMET_APP_ID to run the live TriMet feed tests",
)


@pytest.fixture(scope="module")
async def trimet_schedule(tmp_path_factory) -> GtfsSchedule:
    """Build the TriMet static schedule, including stop times for the test stops."""
    schedule = GtfsSchedule(download_dir_path=tmp_path_factory.mktemp("trimet"))
    await schedule.async_build_schedule(TRIMET_STATIC_URL)
    await schedule.async_load_stop_times(set(TRIMET_STOP_IDS))
    return schedule


@pytest.fixture
def trimet_feed_subject() -> FeedSubject:
    return FeedSubject([f"{TRIMET_TRIP_UPDATE_URL}?appID={TRIMET_APP_ID}"])


async def test_trimet_stop_times_cover_the_test_stops(trimet_schedule):
    """The static data provides the stops these tests monitor."""
    stop_ids = {
        stop_time.stop_id
        for by_sequence in trimet_schedule.stop_times_ds.stop_times.values()
        for stop_time in by_sequence.values()
    }
    assert stop_ids == set(TRIMET_STOP_IDS)


async def test_trimet_arrivals_resolve_through_stop_sequence(
    trimet_feed_subject, trimet_schedule
):
    """
    TriMet omits `stop_id` from its stop time updates, so arrivals can only be
    matched to a stop through the static stop times.
    """
    stops = [StationStop(stop_id, trimet_feed_subject) for stop_id in TRIMET_STOP_IDS]

    await trimet_feed_subject.async_update()
    without_static = sum(len(stop.arrivals) for stop in stops)

    trimet_feed_subject.stop_times_ds = trimet_schedule.stop_times_ds
    await trimet_feed_subject.async_update()
    with_static = sum(len(stop.arrivals) for stop in stops)

    if with_static == 0:
        pytest.skip("the feed reports no service for these stops right now")
    assert with_static >= without_static


async def test_trimet_delays_become_arrival_times(trimet_feed_subject, trimet_schedule):
    """TriMet reports a delay rather than a time, which resolves to a time."""
    trimet_feed_subject.stop_times_ds = trimet_schedule.stop_times_ds
    stops = [StationStop(stop_id, trimet_feed_subject) for stop_id in TRIMET_STOP_IDS]

    await trimet_feed_subject.async_update()

    arrivals = [
        arrival
        for stop in stops
        for arrival in stop.get_time_to_arrivals(
            stop_times_dataset=trimet_schedule.stop_times_ds
        )
    ]

    if not arrivals:
        pytest.skip("the feed reports no service for these stops right now")
    # the feed sends no absolute times, every time comes from a resolved delay
    assert all(arrival.delay is not None for arrival in arrivals)
    assert all(arrival.time is not None for arrival in arrivals)
    # a resolved arrival is within a day of now, not an epoch offset
    assert all(abs(arrival.time) < 24 * 60 * 60 for arrival in arrivals)
