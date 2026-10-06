"""
Composite feed subject, for a stop set served by more than one feed.

An agency may publish part of its service through GTFS Realtime and the rest through
another protocol. TriMet is one: its GTFS Realtime feed covers bus and MAX, while
Portland Streetcar is published only through the Umo IQ feed.

A subscriber must be updated from every feed in one pass, so the subscribers are
reset once and then each feed notifies them. Updating each feed subject on its own
instead would make the second one erase the arrivals of the first.

    subject = MultiFeedSubject(
        [
            (FeedSubject(trimet_urls), None),
            (UmoFeedSubject("portland-sc"), {"193", "194", "195"}),
        ]
    )
    stop = StationStop("11011", subject)
    await subject.async_update()
"""

import asyncio
import logging
from collections.abc import Collection, Iterable
from typing import Any

from aiohttp import ClientSession
from google.transit import gtfs_realtime_pb2

from gtfs_station_stop.feed_subject import FeedSubject

_LOGGER = logging.getLogger(__name__)

# a feed subject, optionally with the routes it alone is trusted for
Child = FeedSubject | tuple[FeedSubject, Collection[str] | None]


def _as_child(child: Child) -> tuple[FeedSubject, frozenset[str]]:
    if isinstance(child, FeedSubject):
        return child, frozenset()
    subject, owned_routes = child
    return subject, frozenset(owned_routes or ())


def _without_routes(
    feed: gtfs_realtime_pb2.FeedMessage, routes: Collection[str]
) -> gtfs_realtime_pb2.FeedMessage:
    """
    Drop the updates for a set of routes from a feed.
    Two feeds that both report a route cannot be deduplicated, as they share no trip
    or vehicle identifier, so a route is taken from one feed only.
    """
    if not routes:
        return feed
    pruned = gtfs_realtime_pb2.FeedMessage()
    pruned.header.CopyFrom(feed.header)
    for entity in feed.entity:
        if (
            entity.HasField("trip_update")
            and entity.trip_update.trip.route_id in routes
        ):
            continue
        if entity.HasField("vehicle") and entity.vehicle.trip.route_id in routes:
            continue
        pruned.entity.add().CopyFrom(entity)
    return pruned


class MultiFeedSubject(FeedSubject):
    """
    Subject in the observer pattern that draws on several feed subjects.

    The children are built by the caller, as each may need its own headers or its own
    protocol, and they share the subscribers of the composite.

    A child may be given the routes it alone is trusted for. Any other child then has
    those routes dropped from its feed, so a route reported by two feeds is not
    counted twice.
    """

    def __init__(self, children: Iterable[Child], **kwargs: Any) -> None:
        # the composite has no feed of its own, its children hold the URIs
        super().__init__([], **kwargs)
        self._children = tuple(_as_child(child) for child in children)
        self._last_errors: dict[FeedSubject, BaseException] = {}

        owned_routes = [routes for _, routes in self._children]
        self._pruned_routes = tuple(
            frozenset().union(*owned_routes[:index], *owned_routes[index + 1 :])
            - routes
            for index, routes in enumerate(owned_routes)
        )

        for subject, _ in self._children:
            subject.subscribers = self.subscribers
        if self._stop_times_ds is not None:
            self.stop_times_ds = self._stop_times_ds
        if self._max_api_calls_per_second is not None:
            self.max_api_calls_per_second = self._max_api_calls_per_second

    @property
    def children(self) -> tuple[FeedSubject, ...]:
        """The feed subjects this one draws on."""
        return tuple(subject for subject, _ in self._children)

    @property
    def last_errors(self) -> dict[FeedSubject, BaseException]:
        """
        The children that failed to update on the last pass.
        A child that fails does not stop the others, so its stops report no arrivals
        for that pass. An update raises only when every child fails.
        """
        return dict(self._last_errors)

    @FeedSubject.stop_times_ds.setter
    def stop_times_ds(self, new_stop_times_ds) -> None:
        self._stop_times_ds = new_stop_times_ds
        for subject, _ in self._children:
            subject.stop_times_ds = new_stop_times_ds

    @FeedSubject.max_api_calls_per_second.setter
    def max_api_calls_per_second(self, new_max_api_calls_per_second) -> None:
        FeedSubject.max_api_calls_per_second.fset(self, new_max_api_calls_per_second)
        for subject, _ in self._children:
            subject.max_api_calls_per_second = self._max_api_calls_per_second

    @FeedSubject.delay_between_api_calls.setter
    def delay_between_api_calls(self, new_delay_between_api_calls) -> None:
        FeedSubject.delay_between_api_calls.fset(self, new_delay_between_api_calls)
        for subject, _ in self._children:
            subject.max_api_calls_per_second = self._max_api_calls_per_second

    def _get_gtfs_feed(self) -> gtfs_realtime_pb2.FeedMessage:
        raise NotImplementedError("a composite feed subject has no feed of its own")

    async def _async_get_gtfs_feed(
        self, session: ClientSession
    ) -> gtfs_realtime_pb2.FeedMessage:
        raise NotImplementedError("a composite feed subject has no feed of its own")

    def _finish_update(
        self,
        feeds: dict[int, gtfs_realtime_pb2.FeedMessage],
        errors: dict[FeedSubject, BaseException],
    ) -> None:
        """
        Reset the subscribers once, then notify them from every feed that was read.
        """
        self._last_errors = errors
        for subject, error in errors.items():
            _LOGGER.warning("Failed to update feed %r: %s", subject, error)
        if errors and not feeds:
            if len(errors) == 1:
                raise next(iter(errors.values()))
            raise ExceptionGroup("no feed could be updated", list(errors.values()))

        self._reset_subscribers()
        for index, feed in feeds.items():
            subject, _ = self._children[index]
            subject._notify_updates(_without_routes(feed, self._pruned_routes[index]))

    def update(self) -> None:
        """Synchronous update of all feeds and subscribers."""
        feeds: dict[int, gtfs_realtime_pb2.FeedMessage] = {}
        errors: dict[FeedSubject, BaseException] = {}
        for index, (subject, _) in enumerate(self._children):
            try:
                feeds[index] = subject._get_gtfs_feed()
            except Exception as error:  # noqa: BLE001 one feed must not stop another
                errors[subject] = error
        self._finish_update(feeds, errors)

    async def async_update(self, session: ClientSession | None = None) -> None:
        """Asynchronous update of all feeds and subscribers."""
        if session is None:
            # create the session context manager if not injected
            async with ClientSession() as _session:
                await self._async_update(_session)
        else:
            await self._async_update(session)

    async def _async_update(self, session: ClientSession) -> None:
        # gather rather than a task group, so one failed feed does not cancel the rest
        results = await asyncio.gather(
            *(subject._async_get_gtfs_feed(session) for subject, _ in self._children),
            return_exceptions=True,
        )

        feeds: dict[int, gtfs_realtime_pb2.FeedMessage] = {}
        errors: dict[FeedSubject, BaseException] = {}
        for index, result in enumerate(results):
            if isinstance(result, BaseException):
                errors[self._children[index][0]] = result
            else:
                feeds[index] = result

        def finish_update() -> None:
            self._finish_update(feeds, errors)

        await asyncio.to_thread(finish_update)
