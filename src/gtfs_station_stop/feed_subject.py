"""Feed Subject"""

import asyncio
import concurrent.futures
import contextlib
import time
from collections import defaultdict
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Any
from weakref import WeakSet

import requests
from aiohttp import ClientSession, ClientTimeout
from google.transit import gtfs_realtime_pb2

from gtfs_station_stop import helpers
from gtfs_station_stop.alert import Alert
from gtfs_station_stop.arrival import Arrival, ArrivalSource
from gtfs_station_stop.schedule import GtfsSchedule, ScheduleRelationship
from gtfs_station_stop.stop_times import StopTimesDataset
from gtfs_station_stop.updatable import Updatable
from gtfs_station_stop.vehicle import Vehicle, from_vehicle_position_message

ScheduledArrivalLimit = int | Mapping[str, int]


class FeedSubject:
    """
    Subject in the observer pattern. Manages the polling of registered endpoints and
    updates subscribed entities.
    """

    def __init__(
        self,
        realtime_feed_uris: Collection[str],
        *,
        headers: dict[str, Any] | None = None,
        max_api_calls_per_second: float | None = None,
        http_timeout: float = 30,
        stop_times_ds: StopTimesDataset | None = None,
        schedule: GtfsSchedule | None = None,
        max_scheduled_arrivals: ScheduledArrivalLimit = 0,
    ) -> None:
        self.realtime_feed_uris = set(realtime_feed_uris)
        self._headers: dict[str, Any] | None = headers
        self._max_api_calls_per_second: float | None = max_api_calls_per_second
        self._http_timeout: float | None = http_timeout
        self._stop_times_ds: StopTimesDataset | None = stop_times_ds
        self.schedule = schedule
        self.max_scheduled_arrivals = max_scheduled_arrivals
        self.subscribers = defaultdict(WeakSet)

    @property
    def stop_times_ds(self) -> StopTimesDataset | None:
        """
        Static stop times used to resolve a stop when a realtime feed identifies a
        stop by `stop_sequence` instead of by `stop_id`.
        """
        return self._stop_times_ds

    @stop_times_ds.setter
    def stop_times_ds(self, new_stop_times_ds: StopTimesDataset | None) -> None:
        self._stop_times_ds = new_stop_times_ds

    def _resolve_stop_id(self, trip_id: str, stop_time_update) -> str | None:
        """
        Get the Stop ID for a StopTimeUpdate.
        A StopTimeUpdate may identify its stop by `stop_sequence` alone, so fall
        back to the static stop times when `stop_id` is not provided.
        see https://gtfs.org/documentation/realtime/reference/#message-stoptimeupdate
        """
        if stop_time_update.stop_id:
            return stop_time_update.stop_id
        if self._stop_times_ds is None or "stop_sequence" not in stop_time_update:
            return None
        stop_time = self._stop_times_ds.get(trip_id, stop_time_update.stop_sequence)
        return stop_time.stop_id if stop_time is not None else None

    def _destination_name(self, trip_update) -> str | None:
        """
        Get the name of a trip's destination, when the feed supplies one.
        GTFS Realtime has no headsign field, so this is None unless a feed adapter
        translates a feed that names its destinations.
        """
        return None

    @property
    def max_scheduled_arrivals(self) -> ScheduledArrivalLimit:
        """Maximum scheduled arrivals to include, globally or per stop."""
        if isinstance(self._max_scheduled_arrivals, dict):
            return self._max_scheduled_arrivals.copy()
        return self._max_scheduled_arrivals

    @max_scheduled_arrivals.setter
    def max_scheduled_arrivals(self, limit: ScheduledArrivalLimit) -> None:
        if isinstance(limit, bool):
            raise TypeError("max_scheduled_arrivals must be an integer or stop map")
        if isinstance(limit, int):
            if limit < 0:
                raise ValueError("max_scheduled_arrivals cannot be negative")
            self._max_scheduled_arrivals = limit
            return
        if not isinstance(limit, Mapping):
            raise TypeError("max_scheduled_arrivals must be an integer or stop map")

        per_stop_limits: dict[str, int] = {}
        for stop_id, stop_limit in limit.items():
            if not isinstance(stop_id, str):
                raise TypeError("stop IDs in max_scheduled_arrivals must be strings")
            if isinstance(stop_limit, bool) or not isinstance(stop_limit, int):
                raise TypeError("scheduled-arrival limits must be integers")
            if stop_limit < 0:
                raise ValueError("scheduled-arrival limits cannot be negative")
            per_stop_limits[stop_id] = stop_limit
        self._max_scheduled_arrivals = per_stop_limits

    @property
    def headers(self) -> dict[str, Any] | None:
        """Headers to be passed to Realtime Feed URLS."""
        return self._headers

    @headers.setter
    def headers(self, new_headers: dict[str, Any] | None) -> None:
        self._headers = new_headers

    @property
    def max_api_calls_per_second(self) -> float | None:
        """Maximum API calls allowed per second, useful for rate-limited APIs."""
        return self._max_api_calls_per_second

    @max_api_calls_per_second.setter
    def max_api_calls_per_second(
        self, new_max_api_calls_per_second: float | None
    ) -> None:
        """Set maximum API calls per second."""
        if new_max_api_calls_per_second is None:
            self._max_api_calls_per_second = None
        else:
            if new_max_api_calls_per_second < 0:
                raise ValueError("max_api_calls_per_second cannot be negative")
            self._max_api_calls_per_second = new_max_api_calls_per_second

    @property
    def delay_between_api_calls(self) -> float | None:
        """Delay between API calls in seconds."""
        if self._max_api_calls_per_second is None:
            return None
        return 1.0 / self._max_api_calls_per_second

    @delay_between_api_calls.setter
    def delay_between_api_calls(self, new_max_delay_between_api_calls) -> None:
        """
        Set delay between API calls in seconds, inverse of maximum calls per second.
        """
        if new_max_delay_between_api_calls is None:
            self._max_api_calls_per_second = None
        else:
            if new_max_delay_between_api_calls < 0:
                raise ValueError("max_delay_between_api_calls cannot be negative")
            self._max_api_calls_per_second = 1.0 / new_max_delay_between_api_calls

    @property
    def http_timeout(self) -> float | None:
        """Timeout for a given HTTP request."""
        return self._http_timeout

    @http_timeout.setter
    def http_timeout(self, new_timeout: float | None) -> None:
        """Timeout for a given HTTP request"""
        self._http_timeout = new_timeout

    def _request_gtfs_feed(self, uri: str) -> bytes | None:
        req: requests.Response = requests.get(
            url=uri, headers=self.headers, timeout=self.http_timeout
        )
        if req.status_code <= 200 and req.status_code < 300:
            return req.content
        req.raise_for_status()

    def _get_gtfs_feed(self) -> gtfs_realtime_pb2.FeedMessage:
        def load_feed_data(_subject, _uri):
            uri_feed = gtfs_realtime_pb2.FeedMessage()
            uri_feed.ParseFromString(_subject._request_gtfs_feed(_uri))
            return uri_feed

        # This is horrifically slow sequentially
        feed = gtfs_realtime_pb2.FeedMessage()
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=len(self.realtime_feed_uris) | 1
        ) as executor:
            futs = [
                executor.submit(load_feed_data, self, uri)
                for uri in self.realtime_feed_uris
            ]
            for fut in concurrent.futures.as_completed(futs):
                feed.MergeFrom(fut.result())

        return feed

    async def _async_request_gtfs_feed(self, session: ClientSession, uri: str) -> bytes:
        async with session.get(
            uri, headers=self.headers, timeout=ClientTimeout(self.http_timeout)
        ) as req:
            if req.status <= 200 and req.status < 300:
                return await req.read()
            else:
                req.raise_for_status()

    async def _async_get_gtfs_feed(
        self, session: ClientSession
    ) -> gtfs_realtime_pb2.FeedMessage:
        async def async_merge_feed(
            merge_into_feed: gtfs_realtime_pb2.FeedMessage,
            merge_from_feed: gtfs_realtime_pb2.FeedMessage,
        ):
            merge_into_feed.MergeFrom(merge_from_feed)

        async def async_load_feed_data(
            _subject,
            _uri,
            main_feed: gtfs_realtime_pb2.FeedMessage,
            task_group: asyncio.TaskGroup,
        ):
            uri_feed = gtfs_realtime_pb2.FeedMessage()
            uri_feed.ParseFromString(
                await _subject._async_request_gtfs_feed(session, _uri)
            )
            task_group.create_task(async_merge_feed(main_feed, uri_feed))

        feed = gtfs_realtime_pb2.FeedMessage()
        async with asyncio.TaskGroup() as tg:
            for uri in self.realtime_feed_uris:
                if self.delay_between_api_calls:
                    await asyncio.sleep(self.delay_between_api_calls)
                tg.create_task(async_load_feed_data(self, uri, feed, tg))
        return feed

    def _get_scheduled_arrivals(
        self, feed: gtfs_realtime_pb2.FeedMessage
    ) -> list[tuple[str, Arrival]]:
        if self.schedule is None:
            return []

        limit = self.max_scheduled_arrivals
        if limit == 0:
            return []

        realtime_trip_ids = {
            entity.trip_update.trip.trip_id
            for entity in feed.entity
            if entity.HasField("trip_update") and entity.trip_update.trip.trip_id
        }
        now = datetime.now()
        end = now + timedelta(hours=24)
        arrivals_by_stop: list[tuple[str, Arrival]] = []
        stop_ids = [
            stop_id
            for stop_id, subscribers in self.subscribers.items()
            if any(hasattr(subscriber, "arrivals") for subscriber in subscribers)
        ]

        for stop_id in stop_ids:
            if isinstance(limit, Mapping) and limit.get(stop_id, 0) == 0:
                continue
            stop_arrivals = self.schedule.get_arrivals_between_times(stop_id, now, end)
            arrivals_by_stop.extend(
                (stop_id, arrival)
                for arrival in stop_arrivals
                if arrival.trip not in realtime_trip_ids
            )

        if isinstance(limit, Mapping):
            selected: list[tuple[str, Arrival]] = []
            for stop_id in stop_ids:
                stop_limit = limit.get(stop_id, 0)
                if stop_limit:
                    selected.extend(
                        sorted(
                            (
                                (arrival_stop_id, arrival)
                                for arrival_stop_id, arrival in arrivals_by_stop
                                if arrival_stop_id == stop_id
                            ),
                            key=lambda item: item[1].time,
                        )[:stop_limit]
                    )
        else:
            selected = sorted(arrivals_by_stop, key=lambda item: item[1].time)[:limit]
        selected.sort(key=lambda item: item[1].time)
        return selected

    @staticmethod
    def _get_current_trip_position(
        trip_update,
        *,
        current_time: float | None = None,
        max_allowed_seconds: float = 180,
    ) -> str | None:
        current_pos = None
        if current_time is None:
            current_time = time.time()
        for stu in trip_update.stop_time_update:
            if "time" not in stu.arrival:
                continue
            delta = abs(current_time - stu.arrival.time)
            if delta < max_allowed_seconds and (
                current_pos is None
                or delta < abs(current_time - current_pos.arrival.time)
            ):
                current_pos = stu
        if current_pos is not None:
            return current_pos.stop_id
        return None

    def _notify_updates(self, feed: gtfs_realtime_pb2.FeedMessage):
        vehicles: dict[str, Vehicle] = {
            vehicle.trip_id: vehicle
            for vehicle in [
                from_vehicle_position_message(e.vehicle)
                for e in feed.entity
                if e.HasField("vehicle") and e.vehicle.HasField("position")
            ]
        }

        for e in feed.entity:
            if e.HasField("trip_update"):
                tu = e.trip_update
                current_station = self._get_current_trip_position(tu)
                destination = None
                with contextlib.suppress(IndexError, AttributeError):
                    destination = self._resolve_stop_id(
                        tu.trip.trip_id, tu.stop_time_update[-1]
                    )

                def _subscribed_stop_time_updates(_tu):
                    for _stu in _tu.stop_time_update:
                        relationship = ScheduleRelationship(_stu.schedule_relationship)
                        if relationship not in {ScheduleRelationship.SCHEDULED}:
                            continue
                        _stop_id = self._resolve_stop_id(_tu.trip.trip_id, _stu)
                        if _stop_id is None or _stop_id not in self.subscribers:
                            continue
                        yield _stop_id, _stu

                for stop_id, stu in _subscribed_stop_time_updates(tu):
                    for sub in (
                        sub
                        for sub in self.subscribers[stop_id]
                        if hasattr(sub, "arrivals")
                    ):
                        arrival = Arrival(
                            route=tu.trip.route_id,
                            trip=tu.trip.trip_id,
                            time=stu.arrival.time if "time" in stu.arrival else None,
                            delay=stu.arrival.delay if "delay" in stu.arrival else None,
                            departure_time=stu.departure.time
                            if "time" in stu.departure
                            else None,
                            departure_delay=stu.departure.delay
                            if "delay" in stu.departure
                            else None,
                            stop_sequence=stu.stop_sequence
                            if "stop_sequence" in stu
                            else None,
                            current_station=current_station,
                            destination=destination,
                            destination_name=self._destination_name(tu),
                            vehicle=vehicles.get(tu.trip.trip_id),
                            source=ArrivalSource.REALTIME,
                        )
                        sub.arrivals.append(arrival)

            if e.HasField("alert"):
                al = e.alert
                ends_at = helpers.is_none_or_ends_at(al)
                if ends_at is not None:
                    for ie in (ie for ie in al.informed_entity):
                        hdr = al.header_text.translation
                        dsc = al.description_text.translation
                        alert = Alert(
                            ends_at=ends_at,
                            header_text={h.language: h.text for h in hdr},
                            description_text={d.language: d.text for d in dsc},
                        )
                        for sub in (
                            sub
                            for sub in self.subscribers[ie.stop_id]
                            | self.subscribers[ie.route_id]
                            if hasattr(sub, "alerts")
                        ):
                            # validate that one of the active periods is current,
                            # then add it
                            sub.alerts.append(alert)

        for stop_id, arrival in self._get_scheduled_arrivals(feed):
            for sub in self.subscribers[stop_id]:
                if hasattr(sub, "arrivals"):
                    sub.arrivals.append(arrival)

    def _reset_subscribers(self) -> None:
        timestamp = time.time()
        for subs in self.subscribers.values():
            for sub in subs:
                sub.begin_update(timestamp)

    def _reset_and_notify(self, feed: gtfs_realtime_pb2.FeedMessage) -> None:
        self._reset_subscribers()
        self._notify_updates(feed)

    def update(self) -> None:
        """Synchronous update of all feeds and subscribers."""
        self._reset_and_notify(self._get_gtfs_feed())

    async def async_update(self, session: ClientSession | None = None) -> None:
        """Asynchronous update of all feeds and subscribers."""

        feed: gtfs_realtime_pb2.FeedMessage | None = None
        if session is None:
            # create the session context manager if not injected
            async with ClientSession() as _session:
                feed = await self._async_get_gtfs_feed(_session)
        else:
            feed = await self._async_get_gtfs_feed(session)

        def reset_and_notify() -> None:
            self._reset_and_notify(feed)

        await asyncio.to_thread(reset_and_notify)

    def subscribe(self, updatable: Updatable) -> None:
        """Add an informed entity as a subscriber."""
        self.subscribers[updatable.id].add(updatable)

    def unsubscribe(self, updatable: Updatable) -> None:
        """Remove an informed entity as a subscriber."""
        self.subscribers[updatable.id].remove(updatable)
