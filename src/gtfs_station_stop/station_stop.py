"""Station Stop."""

import datetime
import time
from copy import copy
from typing import TYPE_CHECKING

from gtfs_station_stop.arrival import Arrival
from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.stop_times import StopTimesDataset
from gtfs_station_stop.updatable import Updatable

if TYPE_CHECKING:
    from gtfs_station_stop.alert import Alert


class StationStop(Updatable):
    """Station Stop."""

    def __init__(self, stop_id: str, updater: FeedSubject) -> None:
        super().__init__()
        self.id = stop_id
        self.updater = updater
        self.updater.subscribe(self)
        self.arrivals: list[Arrival] = []
        self.alerts: list[Alert] = []

    def begin_update(self, timestamp: float | None = None) -> None:
        if timestamp is None:
            timestamp = time.time()
        self.alerts.clear()
        self.arrivals.clear()
        self._last_updated = timestamp

    def get_time_to_arrivals(
        self,
        the_time: float | None = None,
        *,
        stop_times_dataset: StopTimesDataset | None = None,
    ) -> list[Arrival]:
        """Get Time To Arrivals."""
        if the_time is None:
            the_time = time.time()

        def _scheduled_timestamp(
            arrival: Arrival, delay: float, *, departure: bool
        ) -> float | None:
            """
            Apply a delay to the statically scheduled time for this stop.
            GTFS times are relative to the service day and are permitted to exceed
            24 hours, so the timestamp is built from midnight plus an offset, and the
            service day closest to `the_time` is used.
            see https://gtfs.org/documentation/schedule/reference/#stop_timestxt
            """
            if stop_times_dataset is None or arrival.stop_sequence is None:
                return None
            st = stop_times_dataset.get(arrival.trip, arrival.stop_sequence)
            if st is None:
                return None
            gtfs_time = st.departure_time if departure else st.arrival_time
            if gtfs_time is None:
                # fall back to the other time, either may be omitted for a stop
                gtfs_time = st.arrival_time if departure else st.departure_time
            if gtfs_time is None:
                return None
            midnight = datetime.datetime.fromtimestamp(the_time).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            offset = datetime.timedelta(
                hours=gtfs_time.hour,
                minutes=gtfs_time.minute,
                seconds=gtfs_time.second,
            )
            return min(
                (
                    (midnight + datetime.timedelta(days=days) + offset).timestamp()
                    + delay
                    for days in (-1, 0, 1)
                ),
                key=lambda timestamp: abs(timestamp - the_time),
            )

        def _make_relative_arrival(arrival: Arrival) -> Arrival:
            if arrival.time is not None:
                arrival.time = arrival.time - the_time
            elif arrival.delay is not None:
                scheduled = _scheduled_timestamp(
                    arrival, arrival.delay, departure=False
                )
                arrival.time = None if scheduled is None else scheduled - the_time

            if arrival.departure_time is not None:
                arrival.departure_time = arrival.departure_time - the_time
            elif arrival.departure_delay is not None:
                scheduled = _scheduled_timestamp(
                    arrival, arrival.departure_delay, departure=True
                )
                arrival.departure_time = (
                    None if scheduled is None else scheduled - the_time
                )

            return arrival

        return [_make_relative_arrival(copy(a)) for a in self.arrivals]
