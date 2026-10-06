"""Tests for the Umo IQ feed adapter."""

import json
import os
import pathlib

import pytest

from gtfs_station_stop.station_stop import StationStop
from gtfs_station_stop.umo_feed import (
    UMO_JSON_FEED_URL,
    UmoFeedError,
    UmoFeedSubject,
    feed_message_from_umo,
    stop_ids_from_route_config,
    trip_destination_names,
)

TEST_DATA_DIR = pathlib.Path(os.path.dirname(os.path.realpath(__file__))) / "data"

# captured from https://webservices.umoiq.com/service/publicJSONFeed
NOW = 1791241500.0


@pytest.fixture
def umo_predictions() -> dict:
    with open(TEST_DATA_DIR / "umo" / "pred_11011.json") as f:
        return json.load(f)


@pytest.fixture
def umo_vehicle_locations() -> dict:
    with open(TEST_DATA_DIR / "umo" / "veh.json") as f:
        return json.load(f)


@pytest.fixture
def umo_route_config() -> dict:
    with open(TEST_DATA_DIR / "umo" / "route_config.json") as f:
        return json.load(f)


@pytest.fixture
def fake_feed(monkeypatch, umo_route_config, umo_predictions, umo_vehicle_locations):
    """Answer each Umo command from the captured payloads, recording the requests."""
    requested: list[str] = []

    async def fake_request(self, session, uri):
        requested.append(uri)
        if "routeConfig" in uri:
            return umo_route_config
        if "vehicleLocations" in uri:
            return umo_vehicle_locations
        return umo_predictions

    monkeypatch.setattr(UmoFeedSubject, "_async_request_json", fake_request)
    return requested


def test_feed_message_is_built_from_predictions(umo_predictions):
    feed = feed_message_from_umo([umo_predictions], now=NOW)

    trip_updates = [e.trip_update for e in feed.entity if e.HasField("trip_update")]
    assert len(trip_updates) > 0
    # the identifiers of the Portland Streetcar routes serving this stop
    assert {tu.trip.route_id for tu in trip_updates} == {"193", "195"}
    assert all(tu.trip.trip_id.startswith("umo:") for tu in trip_updates)

    stop_time_updates = [stu for tu in trip_updates for stu in tu.stop_time_update]
    assert all(stu.stop_id == "11011" for stu in stop_time_updates)
    # the feed reports absolute times, so no static resolution is needed
    assert all(stu.arrival.time > NOW for stu in stop_time_updates)
    assert all(stu.departure.time == stu.arrival.time for stu in stop_time_updates)


def test_feed_message_without_vehicle_locations_has_no_vehicles(umo_predictions):
    feed = feed_message_from_umo([umo_predictions], now=NOW)

    assert not any(e.HasField("vehicle") for e in feed.entity)


def test_feed_message_attaches_vehicles(umo_predictions, umo_vehicle_locations):
    feed = feed_message_from_umo([umo_predictions], umo_vehicle_locations, now=NOW)

    vehicles = [e.vehicle for e in feed.entity if e.HasField("vehicle")]
    assert len(vehicles) > 0
    assert all(v.trip.trip_id.startswith("umo:") for v in vehicles)
    assert all(v.HasField("position") for v in vehicles)
    # Portland, Oregon
    assert all(44 < v.position.latitude < 46 for v in vehicles)
    assert all(-124 < v.position.longitude < -122 for v in vehicles)
    # the feed reports the age of a report, which becomes a time at or before now
    assert all(v.timestamp <= NOW for v in vehicles)


def test_feed_message_from_empty_predictions():
    feed = feed_message_from_umo([{"copyright": "Portland Streetcar"}], now=NOW)

    assert len(feed.entity) == 0
    assert feed.header.timestamp == int(NOW)


def test_single_element_collections_are_accepted():
    """The feed omits the enclosing list when a collection holds one element."""
    payload = {
        "predictions": {
            "routeTag": "193",
            "stopTag": "11011",
            "direction": {
                "prediction": {
                    "tripTag": "341",
                    "epochTime": "1791241803887",
                    "vehicle": "021",
                },
                "title": "NS Line to South Waterfront",
            },
        }
    }

    feed = feed_message_from_umo([payload], now=NOW)

    assert len(feed.entity) == 1
    stop_time_update = feed.entity[0].trip_update.stop_time_update[0]
    assert stop_time_update.stop_id == "11011"
    assert stop_time_update.arrival.time == 1791241803


def test_predictions_for_a_trip_at_several_stops_are_one_trip_update():
    def payload(stop_tag: str, epoch_time: str) -> dict:
        return {
            "predictions": {
                "routeTag": "193",
                "stopTag": stop_tag,
                "direction": {
                    "prediction": {"tripTag": "341", "epochTime": epoch_time}
                },
            }
        }

    feed = feed_message_from_umo(
        [payload("11011", "1791241803887"), payload("10766", "1791241598626")],
        now=NOW,
    )

    assert len(feed.entity) == 1
    # the stops of a trip are ordered by arrival time
    assert [stu.stop_id for stu in feed.entity[0].trip_update.stop_time_update] == [
        "10766",
        "11011",
    ]


def test_error_payload_raises():
    payload = {
        "Error": {
            "shouldRetry": "false",
            "content": "stopId=99999 is not valid for agency=portland-sc",
        }
    }

    with pytest.raises(UmoFeedError, match="stopId=99999 is not valid"):
        feed_message_from_umo([payload], now=NOW)


def test_umo_feed_subject_builds_uris_from_subscribers():
    subject = UmoFeedSubject("portland-sc")
    stop = StationStop("11011", subject)

    assert subject.realtime_feed_uris == set()
    assert list(subject._subscribed_stop_ids()) == [stop.id]
    assert subject.predictions_uri(stop.id) == (
        f"{UMO_JSON_FEED_URL}?command=predictions"
        "&a=portland-sc&stopId=11011&useShortTitles=false"
    )
    assert subject.vehicle_locations_uri() == (
        f"{UMO_JSON_FEED_URL}?command=vehicleLocations&a=portland-sc&t=0"
    )


async def test_umo_feed_subject_updates_subscribers(fake_feed):
    subject = UmoFeedSubject("portland-sc")
    stop = StationStop("11011", subject)

    await subject.async_update()

    assert len(stop.arrivals) > 0
    assert {arrival.route for arrival in stop.arrivals} == {"193", "195"}
    # absolute times come straight from the feed, no stop times dataset is needed
    assert all(arrival.time is not None for arrival in stop.arrivals)
    assert any(arrival.vehicle is not None for arrival in stop.arrivals)


async def test_umo_feed_subject_with_no_subscribers_makes_no_requests(fake_feed):
    subject = UmoFeedSubject("portland-sc")

    await subject.async_update()

    assert fake_feed == []


def test_trip_destination_names_are_mapped(umo_predictions):
    """The feed names a destination, which GTFS Realtime cannot carry."""
    destination_names = trip_destination_names([umo_predictions])

    assert len(destination_names) > 0
    assert all(trip_id.startswith("umo:") for trip_id in destination_names)
    assert "NS Line to South Waterfront" in destination_names.values()


def test_trip_destination_names_without_a_title():
    payload = {
        "predictions": {
            "routeTag": "193",
            "stopTag": "11011",
            "direction": {
                "prediction": {"tripTag": "341", "epochTime": "1791241803887"}
            },
        }
    }

    assert trip_destination_names([payload]) == {}


async def test_arrivals_carry_the_destination_name(fake_feed):
    subject = UmoFeedSubject("portland-sc", include_vehicles=False)
    stop = StationStop("11011", subject)

    await subject.async_update()

    assert len(stop.arrivals) > 0
    assert all(arrival.destination_name is not None for arrival in stop.arrivals)
    assert "NS Line to South Waterfront" in {
        arrival.destination_name for arrival in stop.arrivals
    }


def test_stop_ids_from_route_config(umo_route_config):
    stop_ids = stop_ids_from_route_config(umo_route_config)

    assert "11011" in stop_ids
    assert "10766" in stop_ids
    # a TriMet bus stop, which this agency does not serve
    assert "1496" not in stop_ids


async def test_stops_of_another_agency_are_not_requested(fake_feed):
    """
    The subscribers may be shared with another feed, as in a MultiFeedSubject, and
    the feed rejects a request for a stop the agency does not serve.
    """
    subject = UmoFeedSubject("portland-sc", include_vehicles=False)
    streetcar_stop = StationStop("11011", subject)
    trimet_stop = StationStop("1496", subject)

    await subject.async_update()

    assert subject.agency_stop_ids is not None
    assert len([uri for uri in fake_feed if "routeConfig" in uri]) == 1
    assert [uri for uri in fake_feed if "stopId=1496" in uri] == []
    assert len([uri for uri in fake_feed if "stopId=11011" in uri]) == 1
    assert len(streetcar_stop.arrivals) > 0
    assert len(trimet_stop.arrivals) == 0


async def test_the_route_config_is_read_once(fake_feed):
    subject = UmoFeedSubject("portland-sc", include_vehicles=False)
    # the subscribers are held weakly, so the stop must stay referenced
    stop = StationStop("11011", subject)

    await subject.async_update()
    await subject.async_update()

    assert len(stop.arrivals) > 0

    assert len([uri for uri in fake_feed if "routeConfig" in uri]) == 1


async def test_a_rejected_stop_does_not_fail_the_update(monkeypatch, umo_predictions):
    """An error for one stop leaves the other stops reporting."""
    rejection = {
        "Error": {
            "shouldRetry": "false",
            "content": "stopId=10766 is not valid for agency=portland-sc",
        }
    }

    async def fake_request(self, session, uri):
        if "routeConfig" in uri:
            return {"route": [{"tag": "193", "stop": [{"tag": "11011"}]}]}
        return rejection if "stopId=10766" in uri else umo_predictions

    monkeypatch.setattr(UmoFeedSubject, "_async_request_json", fake_request)

    subject = UmoFeedSubject("portland-sc", include_vehicles=False)
    subject.agency_stop_ids = {"11011", "10766"}
    good_stop = StationStop("11011", subject)
    rejected_stop = StationStop("10766", subject)

    await subject.async_update()

    assert len(good_stop.arrivals) > 0
    assert len(rejected_stop.arrivals) == 0
