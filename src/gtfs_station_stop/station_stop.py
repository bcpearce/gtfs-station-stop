"""Station Stop."""

import datetime
import time
from copy import copy
from typing import TYPE_CHECKING

from gtfs_station_stop.arrival import Arrival
from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.stop_times import GtfsArrivalDepartureTime, StopTimesDataset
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

        def _make_relative_arrival(arrival: Arrival) -> Arrival:
            def _time_to_scheduled_stop(
                scheduled: GtfsArrivalDepartureTime | None, delay: float | None
            ) -> float | None:
                """Seconds from now until a scheduled stop time, plus a delay."""
                if scheduled is None or delay is None:
                    return None
                now = datetime.datetime.fromtimestamp(the_time)
                # Stop times may exceed 24:00 for service after midnight; that
                # stop is on the service day that many days back.
                # see https://gtfs.org/documentation/schedule/reference/#stop_timestxt
                service_day = now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ) - datetime.timedelta(days=scheduled.hour // 24)
                scheduled_stop = service_day + datetime.timedelta(
                    hours=scheduled.hour,
                    minutes=scheduled.minute,
                    seconds=scheduled.second,
                )
                return scheduled_stop.timestamp() + delay - the_time

            st = (
                stop_times_dataset.get(arrival.trip, arrival.stop_sequence)
                if stop_times_dataset is not None
                else None
            )

            if arrival.time is not None:
                arrival.time = arrival.time - the_time
            elif st is not None:
                arrival.time = _time_to_scheduled_stop(
                    st.arrival_time or st.departure_time, arrival.delay
                )

            if arrival.departure_time is not None:
                arrival.departure_time = arrival.departure_time - the_time
            elif st is not None:
                arrival.departure_time = _time_to_scheduled_stop(
                    st.departure_time or st.arrival_time, arrival.departure_delay
                )

            return arrival

        return [_make_relative_arrival(copy(a)) for a in self.arrivals]
