"""
Live test of a TriMet and Portland Streetcar feed merged into one subject.

TriMet publishes bus and MAX through GTFS Realtime, and Portland Streetcar only
through the Umo IQ feed, so a stop list covering both needs two feeds updated in one
pass. They are skipped unless an app ID is provided in the environment, and they
download a large static dataset, so they are not part of a normal run:

    TRIMET_APP_ID=<your app id> uv run pytest tests/test_merged_feed.py

Never commit an app ID, pass it in the environment or a local `.env` file.
see https://github.com/bcpearce/homeassistant-gtfs-realtime/issues/137
"""

import os

import pytest

from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.multi_feed_subject import MultiFeedSubject
from gtfs_station_stop.schedule import GtfsSchedule
from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.umo_feed import UmoFeedSubject

TRIMET_APP_ID = os.environ.get("TRIMET_APP_ID")
TRIMET_STATIC_URL = "https://developer.trimet.org/schedule/gtfs.zip"
TRIMET_TRIP_UPDATE_URL = "https://developer.trimet.org/ws/V1/TripUpdate/"
UMO_AGENCY = "portland-sc"
# the Portland Streetcar routes, which TriMet's realtime feed does not carry
STREETCAR_ROUTE_IDS = {"193", "194", "195"}
# a TriMet bus stop and a Portland Streetcar stop
TRIMET_STOP_ID = "1496"
STREETCAR_STOP_ID = "11011"

pytestmark = pytest.mark.skipif(
    not TRIMET_APP_ID,
    reason="set TRIMET_APP_ID to run the live merged feed test",
)


@pytest.fixture(scope="module")
async def schedule(tmp_path_factory) -> GtfsSchedule:
    schedule = GtfsSchedule(download_dir_path=tmp_path_factory.mktemp("trimet"))
    await schedule.async_build_schedule(TRIMET_STATIC_URL)
    await schedule.async_load_stop_times({TRIMET_STOP_ID, STREETCAR_STOP_ID})
    return schedule


@pytest.fixture
def merged_feed_subject(schedule) -> MultiFeedSubject:
    subject = MultiFeedSubject(
        [
            (FeedSubject([f"{TRIMET_TRIP_UPDATE_URL}?appID={TRIMET_APP_ID}"]), None),
            (UmoFeedSubject(UMO_AGENCY), STREETCAR_ROUTE_IDS),
        ]
    )
    # the TriMet feed identifies a stop by stop_sequence, the Umo feed by stop id
    subject.stop_times_ds = schedule.stop_times_ds
    return subject


async def test_both_feeds_report_in_one_update(merged_feed_subject):
    """One update serves a stop from each feed, neither erasing the other."""
    trimet_stop = StationStop(TRIMET_STOP_ID, merged_feed_subject)
    streetcar_stop = StationStop(STREETCAR_STOP_ID, merged_feed_subject)

    await merged_feed_subject.async_update()

    assert merged_feed_subject.last_errors == {}
    # the streetcar routes come from the Umo feed, which names its destinations
    assert len(streetcar_stop.arrivals) > 0
    assert {a.route for a in streetcar_stop.arrivals} <= STREETCAR_ROUTE_IDS
    assert all(a.destination_name for a in streetcar_stop.arrivals)
    # the TriMet routes are resolved from a delay against the static schedule, and
    # GTFS Realtime cannot name a destination
    assert {a.route for a in trimet_stop.arrivals}.isdisjoint(STREETCAR_ROUTE_IDS)
    assert all(a.destination_name is None for a in trimet_stop.arrivals)
    if not trimet_stop.arrivals:
        pytest.skip("the TriMet feed reports no service for its test stop right now")
    assert all(a.delay is not None for a in trimet_stop.arrivals)


async def test_merged_arrivals_are_all_resolved(merged_feed_subject, schedule):
    stops = [
        StationStop(stop_id, merged_feed_subject)
        for stop_id in (TRIMET_STOP_ID, STREETCAR_STOP_ID)
    ]

    await merged_feed_subject.async_update()
    arrivals = [
        arrival
        for stop in stops
        for arrival in stop.get_time_to_arrivals(
            stop_times_dataset=schedule.stop_times_ds
        )
    ]

    assert len(arrivals) > 0
    assert all(arrival.time is not None for arrival in arrivals)
    assert all(arrival.destination != arrival.route for arrival in arrivals)
    assert all(abs(arrival.time) < 24 * 60 * 60 for arrival in arrivals)
