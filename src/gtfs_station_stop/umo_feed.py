"""
Adapter for Umo IQ (formerly NextBus) prediction feeds.

Some agencies publish realtime predictions only through the Umo IQ public feed and
have no GTFS Realtime endpoint. Portland Streetcar (agency tag `portland-sc`) is one
of them; its stops appear in TriMet's static GTFS but never in TriMet's GTFS Realtime
TripUpdate feed.

The Umo IQ feed is not GTFS Realtime, so this module translates it into a
`FeedMessage`. Everything downstream of `FeedSubject._notify_updates` is then
unchanged, and a Umo-backed stop behaves like any other stop.

The identifiers line up with GTFS static data for Portland Streetcar:

* `stopTag` is the GTFS `stop_id`
* `routeTag` is the GTFS `route_id`
* `tripTag` is **not** the GTFS `trip_id`, so it is prefixed to keep it from
  colliding with a real trip id from another feed.

The public feed requires no API key.
see https://retro.umoiq.com/xmlFeedDocs/NextBusXMLFeed.pdf
"""

import asyncio
import logging
import time
from collections.abc import Collection, Iterable, Iterator
from typing import Any

import requests
from aiohttp import ClientSession, ClientTimeout
from google.transit import gtfs_realtime_pb2

from gtfs_station_stop.feed_subject import FeedSubject

_LOGGER = logging.getLogger(__name__)

UMO_JSON_FEED_URL = "https://webservices.umoiq.com/service/publicJSONFeed"

TRIP_ID_PREFIX = "umo:"

Payload = dict[str, Any]


class UmoFeedError(Exception):
    """The Umo IQ feed reported an error instead of a result."""


def _as_list(value: Any) -> list[Any]:
    """
    Normalize a Umo collection.

    The feed omits the enclosing list when a collection holds a single element, so
    `direction` and `prediction` may each be either an object or a list of objects.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _raise_for_error(payload: Payload) -> Payload:
    error = payload.get("Error")
    if error is not None:
        content = error.get("content") if isinstance(error, dict) else error
        raise UmoFeedError(str(content).strip())
    return payload


def _trip_id(trip_tag: str) -> str:
    """
    Namespace a Umo trip tag.

    A trip tag is unique only within the Umo feed and is numeric, like a GTFS trip id,
    so an unprefixed tag could match an unrelated trip from a GTFS Realtime feed.
    """
    return f"{TRIP_ID_PREFIX}{trip_tag}"


def _predictions(payload: Payload) -> Iterator[tuple[str, str, str | None, Payload]]:
    """
    Yield the (route_tag, stop_tag, direction_title, prediction) of a predictions
    payload. The direction title names the destination, like
    "NS Line to South Waterfront".
    """
    for stop in _as_list(_raise_for_error(payload).get("predictions")):
        route_tag = stop.get("routeTag")
        stop_tag = stop.get("stopTag")
        if route_tag is None or stop_tag is None:
            continue
        for direction in _as_list(stop.get("direction")):
            title = direction.get("title")
            for prediction in _as_list(direction.get("prediction")):
                yield route_tag, stop_tag, title, prediction


def trip_destination_names(predictions: Iterable[Payload]) -> dict[str, str]:
    """
    Map a trip id to the destination the feed names for it.
    GTFS Realtime cannot carry a headsign, so this is kept beside the feed message.
    """
    return {
        _trip_id(prediction["tripTag"]): title
        for payload in predictions
        for _, _, title, prediction in _predictions(payload)
        if title and prediction.get("tripTag") is not None
    }


def stop_ids_from_route_config(payload: Payload) -> frozenset[str]:
    """
    Get every stop of an agency from a routeConfig payload.
    An agency feed rejects a request for a stop it does not serve, so the stops of a
    composite feed must be narrowed to the ones this agency has.
    """
    return frozenset(
        stop["tag"]
        for route in _as_list(_raise_for_error(payload).get("route"))
        for stop in _as_list(route.get("stop"))
        if stop.get("tag") is not None
    )


def _arrival_time(prediction: Payload) -> int | None:
    """Get the absolute arrival time of a prediction, in seconds."""
    epoch_time = prediction.get("epochTime")
    if epoch_time is None:
        return None
    # the feed reports milliseconds
    return int(epoch_time) // 1000


def _vehicle_positions(
    payload: Payload, *, now: float
) -> dict[str, gtfs_realtime_pb2.VehiclePosition]:
    """Build the vehicle positions in a vehicleLocations payload, keyed by vehicle."""
    positions: dict[str, gtfs_realtime_pb2.VehiclePosition] = {}
    for vehicle in _as_list(_raise_for_error(payload).get("vehicle")):
        vehicle_id = vehicle.get("id")
        if vehicle_id is None or "lat" not in vehicle or "lon" not in vehicle:
            continue
        position = gtfs_realtime_pb2.VehiclePosition()
        position.position.latitude = float(vehicle["lat"])
        position.position.longitude = float(vehicle["lon"])
        if "heading" in vehicle:
            position.position.bearing = float(vehicle["heading"])
        # the feed reports the age of the report rather than its time
        position.timestamp = int(now - float(vehicle.get("secsSinceReport", 0)))
        positions[vehicle_id] = position
    return positions


def feed_message_from_umo(
    predictions: Iterable[Payload],
    vehicle_locations: Payload | None = None,
    *,
    now: float | None = None,
) -> gtfs_realtime_pb2.FeedMessage:
    """
    Translate Umo IQ payloads into a GTFS Realtime feed message.

    Predictions for the same trip are gathered into one trip update, ordered by
    arrival time, so the result has the shape of a GTFS Realtime feed.
    """
    if now is None:
        now = time.time()
    positions = (
        {}
        if vehicle_locations is None
        else _vehicle_positions(vehicle_locations, now=now)
    )

    # (route_tag, trip_tag) -> stop_tag -> (arrival_time, vehicle_id)
    trips: dict[tuple[str, str], dict[str, tuple[int, str | None]]] = {}
    for route_tag, stop_tag, _, prediction in (
        item for payload in predictions for item in _predictions(payload)
    ):
        arrival_time = _arrival_time(prediction)
        trip_tag = prediction.get("tripTag")
        if arrival_time is None or trip_tag is None:
            continue
        stops = trips.setdefault((route_tag, trip_tag), {})
        # keep the earliest prediction when a stop is reported more than once
        if stop_tag not in stops or arrival_time < stops[stop_tag][0]:
            stops[stop_tag] = (arrival_time, prediction.get("vehicle"))

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = int(now)

    for (route_tag, trip_tag), stops in trips.items():
        trip_id = _trip_id(trip_tag)
        entity = feed.entity.add()
        entity.id = f"trip_update:{trip_id}"
        entity.trip_update.trip.trip_id = trip_id
        entity.trip_update.trip.route_id = route_tag
        entity.trip_update.timestamp = int(now)
        for stop_tag, (arrival_time, _) in sorted(
            stops.items(), key=lambda item: item[1][0]
        ):
            stop_time_update = entity.trip_update.stop_time_update.add()
            stop_time_update.stop_id = stop_tag
            stop_time_update.arrival.time = arrival_time
            # the feed reports one time for a stop, which is when the vehicle is
            # expected to be there
            stop_time_update.departure.time = arrival_time

        vehicle_id = next(
            (vehicle for _, vehicle in stops.values() if vehicle is not None), None
        )
        position = positions.get(vehicle_id) if vehicle_id is not None else None
        if position is not None:
            vehicle_entity = feed.entity.add()
            vehicle_entity.id = f"vehicle:{trip_id}"
            vehicle_entity.vehicle.CopyFrom(position)
            vehicle_entity.vehicle.trip.trip_id = trip_id
            vehicle_entity.vehicle.trip.route_id = route_tag
            vehicle_entity.vehicle.vehicle.id = vehicle_id

    return feed


class UmoFeedSubject(FeedSubject):
    """
    Feed subject backed by the Umo IQ public feed.

    Predictions are requested per subscribed stop, as the feed has no way to ask for
    every prediction of an agency at once. `max_api_calls_per_second` throttles those
    requests, and the feed is rate limited per client, so set it for an agency with
    many stops.

        subject = UmoFeedSubject("portland-sc", max_api_calls_per_second=2)
        stop = StationStop("11011", subject)
        await subject.async_update()
    """

    def __init__(
        self,
        agency: str,
        *,
        feed_url: str = UMO_JSON_FEED_URL,
        include_vehicles: bool = True,
        **kwargs: Any,
    ) -> None:
        # the URIs are derived from the subscribers, so none are registered
        super().__init__([], **kwargs)
        self.agency = agency
        self.feed_url = feed_url
        self.include_vehicles = include_vehicles
        self._destination_names: dict[str, str] = {}
        self._agency_stop_ids: frozenset[str] | None = None

    def _destination_name(self, trip_update) -> str | None:
        """Get the destination the feed named for this trip."""
        return self._destination_names.get(trip_update.trip.trip_id)

    @property
    def agency_stop_ids(self) -> frozenset[str] | None:
        """
        The stops this agency serves, once the feed has reported them.
        This is None until the first update, which reads the route configuration.
        """
        return self._agency_stop_ids

    @agency_stop_ids.setter
    def agency_stop_ids(self, new_agency_stop_ids: Collection[str] | None) -> None:
        self._agency_stop_ids = (
            None if new_agency_stop_ids is None else frozenset(new_agency_stop_ids)
        )

    def route_config_uri(self) -> str:
        """URI for the routes of the agency, including the stops they serve."""
        return f"{self.feed_url}?command=routeConfig&a={self.agency}&terse=true"

    def predictions_uri(self, stop_id: str) -> str:
        """URI for the predictions of one stop."""
        return (
            f"{self.feed_url}?command=predictions"
            f"&a={self.agency}&stopId={stop_id}&useShortTitles=false"
        )

    def vehicle_locations_uri(self) -> str:
        """URI for the current locations of every vehicle of the agency."""
        return f"{self.feed_url}?command=vehicleLocations&a={self.agency}&t=0"

    def _subscribed_stop_ids(self) -> Collection[str]:
        """
        The subscribed stops this agency can report.
        The subscribers may be shared with another feed, as in a MultiFeedSubject, so
        a stop of another agency is left out rather than requested and rejected.
        """
        stop_ids = [
            stop_id for stop_id, subscribers in self.subscribers.items() if subscribers
        ]
        if self._agency_stop_ids is None:
            return stop_ids
        return [stop_id for stop_id in stop_ids if stop_id in self._agency_stop_ids]

    def _has_subscribers(self) -> bool:
        return any(self.subscribers.values())

    def _usable(self, payload: Payload) -> bool:
        """
        Check a payload, keeping an error from one stop from failing the update.
        """
        try:
            _raise_for_error(payload)
        except UmoFeedError as error:
            _LOGGER.warning("Feed for agency %s reported: %s", self.agency, error)
            return False
        return True

    def _request_json(self, uri: str) -> Payload:
        response = requests.get(
            url=uri, headers=self.headers, timeout=self.http_timeout
        )
        response.raise_for_status()
        return response.json()

    async def _async_request_json(self, session: ClientSession, uri: str) -> Payload:
        async with session.get(
            uri, headers=self.headers, timeout=ClientTimeout(self.http_timeout)
        ) as response:
            response.raise_for_status()
            # the feed serves JSON as text/plain
            return await response.json(content_type=None)

    def _get_gtfs_feed(self) -> gtfs_realtime_pb2.FeedMessage:
        if self._agency_stop_ids is None and self._has_subscribers():
            self._agency_stop_ids = stop_ids_from_route_config(
                self._request_json(self.route_config_uri())
            )
        predictions = [
            payload
            for payload in (
                self._request_json(self.predictions_uri(stop_id))
                for stop_id in self._subscribed_stop_ids()
            )
            if self._usable(payload)
        ]
        vehicle_locations = (
            self._request_json(self.vehicle_locations_uri())
            if self.include_vehicles and predictions
            else None
        )
        self._destination_names = trip_destination_names(predictions)
        return feed_message_from_umo(predictions, vehicle_locations)

    async def _async_get_gtfs_feed(
        self, session: ClientSession
    ) -> gtfs_realtime_pb2.FeedMessage:
        if self._agency_stop_ids is None and self._has_subscribers():
            self._agency_stop_ids = stop_ids_from_route_config(
                await self._async_request_json(session, self.route_config_uri())
            )

        uris = [
            self.predictions_uri(stop_id) for stop_id in self._subscribed_stop_ids()
        ]
        if self.include_vehicles and uris:
            uris.append(self.vehicle_locations_uri())

        async def request(uri: str) -> Payload:
            return await self._async_request_json(session, uri)

        async with asyncio.TaskGroup() as task_group:
            tasks = []
            for uri in uris:
                if self.delay_between_api_calls:
                    await asyncio.sleep(self.delay_between_api_calls)
                tasks.append(task_group.create_task(request(uri)))

        payloads = [task.result() for task in tasks]
        vehicle_locations = (
            payloads.pop() if self.include_vehicles and payloads else None
        )
        payloads = [payload for payload in payloads if self._usable(payload)]
        self._destination_names = trip_destination_names(payloads)
        return feed_message_from_umo(payloads, vehicle_locations)
